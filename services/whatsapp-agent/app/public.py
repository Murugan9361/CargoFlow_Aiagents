"""The internet-facing app: Meta's webhook and nothing else.

It runs as its own process on its own port, so exposing it through a tunnel or
proxy does not expose the conversations, the reply API or the demo page.
It only records messages; the main service's worker sends the replies.
"""
import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.db import make_engine
from cargoflow_shared.logging import configure_logging

from app.adapters.meta import required_env
from app.services import conversations

log = logging.getLogger(__name__)
MAX_BODY = 3 * 1024 * 1024
IGNORED_TYPES = {"reaction", "system"}


def read_message(message: dict[str, Any]) -> tuple[str, bool]:
    """Returns (text to store, whether the script can handle it)."""
    kind = message.get("type", "unknown")
    interactive = message.get("interactive") or {}
    text = (
        (message.get("text") or {}).get("body")
        or (message.get("button") or {}).get("text")
        or (interactive.get("button_reply") or {}).get("title")
        or (interactive.get("list_reply") or {}).get("title")
    )
    return (text, True) if text else (f"[{kind} message]", False)


def process(engine: Engine, payload: dict[str, Any], phone_number_id: str) -> None:
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if change.get("field") != "messages":
                continue
            if (value.get("metadata") or {}).get("phone_number_id") != phone_number_id:
                continue
            names = {}
            for contact in value.get("contacts") or []:
                name = (contact.get("profile") or {}).get("name")
                for key in (contact.get("wa_id"), contact.get("user_id")):
                    if key:
                        names[key] = name
            for message in value.get("messages") or []:
                sender = message.get("from") or message.get("from_user_id")
                if not sender or not message.get("id") or message.get("type") in IGNORED_TYPES:
                    continue
                text, supported = read_message(message)
                conversations.receive(engine, sender, names.get(sender), text, message["id"],
                                      provider="meta", supported=supported)
            for status in value.get("statuses") or []:
                if status.get("status") == "failed" and status.get("id"):
                    log.error("Meta could not deliver a message", extra={"errors": status.get("errors")})
                    conversations.mark_failed(engine, status["id"])


def create_app(app_secret: str, verify_token: str, phone_number_id: str, engine: Engine) -> FastAPI:
    app = FastAPI(title="CargoFlow whatsapp-webhook", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/webhooks/meta", response_class=PlainTextResponse)
    def verify(
        mode: str = Query("", alias="hub.mode"),
        token: str = Query("", alias="hub.verify_token"),
        challenge: str = Query("", alias="hub.challenge"),
    ) -> str:
        if mode != "subscribe" or not hmac.compare_digest(token.encode(), verify_token.encode()):
            raise HTTPException(403, "Verification failed")
        return challenge

    @app.post("/webhooks/meta")
    async def receive(request: Request) -> dict[str, str]:
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_BODY:
                raise HTTPException(413, "Payload too large")
        expected = "sha256=" + hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
        given = request.headers.get("x-hub-signature-256", "")
        if not hmac.compare_digest(expected.encode(), given.encode("latin-1")):
            raise HTTPException(401, "Invalid signature")
        # A database error becomes a 500, so Meta retries; message ids make the retry safe.
        await run_in_threadpool(process, engine, json.loads(raw), phone_number_id)
        return {"status": "ok"}

    return app


def build() -> FastAPI:
    configure_logging("whatsapp-webhook")
    return create_app(required_env("META_APP_SECRET"), required_env("META_VERIFY_TOKEN"),
                      required_env("META_PHONE_NUMBER_ID"), make_engine())
