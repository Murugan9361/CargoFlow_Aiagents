"""HTTP surface of the kit. The gateway exposes it as /api/<agent>/..."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from cargoflow_shared.agent_kit.chat import ChatEngine
from cargoflow_shared.agent_kit.context import ContextPatch
from cargoflow_shared.agent_kit.kit import ActionError, AgentKit, KitError, iso
from cargoflow_shared.flow import RouteNotAllowed
from cargoflow_shared.llm.providers import ProviderError
from cargoflow_shared.logging import redact

log = logging.getLogger(__name__)
ACTOR = "owner"


class SessionIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    lead_id: str | None = Field(default=None, max_length=64)
    use_draft: bool = False


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


class HandoffIn(BaseModel):
    to: str
    reason: str = Field(min_length=1, max_length=1000)
    trigger: str | None = None
    lead_id: str | None = Field(default=None, max_length=64)
    payload: dict[str, Any] | None = None


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str | None = None
    model: str | None = None
    max_tokens: int | None = Field(default=None, ge=16, le=16000)
    daily_spend_cap_usd: float | None = Field(default=None, ge=0)
    daily_token_cap: int | None = Field(default=None, ge=0)
    use_shared_key: bool | None = None
    enabled: bool | None = None
    paused: bool | None = None
    edge_modes: dict[str, str] | None = None


class SecretIn(BaseModel):
    api_key: str = Field(min_length=20, max_length=300, pattern=r"^\S+$", repr=False)


class RollbackIn(BaseModel):
    version: int


class InboxPatch(BaseModel):
    status: str = Field(pattern="^(waiting|in_progress|done)$")


def build_router(kit: AgentKit) -> APIRouter:
    r = APIRouter()
    a = APIRouter(prefix="/agent")  # settings, keys, context: /settings already exists in some services
    chat = ChatEngine(kit)
    m = kit.m

    # ---- chat --------------------------------------------------------------------------------
    @r.post("/chat/sessions", status_code=201, tags=["chat"])
    async def create_session(body: SessionIn) -> dict[str, Any]:
        return await kit.db(lambda s: chat.create_session(s, body.title, body.lead_id, body.use_draft))

    @r.get("/chat/sessions", tags=["chat"])
    async def list_sessions() -> list[dict[str, Any]]:
        return await kit.db(chat.list_sessions)

    @r.get("/chat/sessions/{session_id}", tags=["chat"])
    async def get_session(session_id: str) -> dict[str, Any]:
        return await kit.db(lambda s: chat.get_session(s, session_id))

    @r.post("/chat/sessions/{session_id}/messages", tags=["chat"])
    async def send_message(session_id: str, body: MessageIn) -> StreamingResponse:
        await kit.db(lambda s: chat.get_session(s, session_id))  # 404 before streaming starts
        return StreamingResponse(
            chat.stream(session_id, body.content),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @r.post("/chat/sessions/{session_id}/handoff", tags=["chat"])
    async def handoff(session_id: str, body: HandoffIn) -> dict[str, Any]:
        session = await kit.db(lambda s: chat.get_session(s, session_id))
        lead_id = body.lead_id or session["lead_id"]
        if not lead_id:
            raise KitError(422, "This chat has no lead. Give lead_id.")
        payload = body.payload
        if payload is None:
            last = next((x["result"] for x in reversed(session["messages"]) if x["result"]), None) or {}
            payload = {
                **(last.get("payload") or {}),
                **({"score": last["score"]} if last.get("score") is not None else {}),
            }
        return await kit.pass_lead(
            lead_id=lead_id,
            to=body.to,
            reason=body.reason,
            trigger=body.trigger,
            payload=payload,
            session_id=session_id,
            actor=ACTOR,
        )

    # ---- inbox, outbox, approvals ------------------------------------------------------------
    @r.get("/inbox", tags=["handoff"])
    async def inbox(status: str | None = None) -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            q = s.query(m.InboxItem).order_by(m.InboxItem.id.desc()).limit(200)
            if status:
                q = q.filter(m.InboxItem.status == status)
            rows = q.all()
            waiting = s.query(m.InboxItem).filter(m.InboxItem.status == "waiting").count()
            return {
                "waiting": waiting,
                "items": [
                    {
                        "id": x.id,
                        "handoff_id": x.handoff_id,
                        "lead_id": x.lead_id,
                        "from": x.from_agent,
                        "kind": x.kind,
                        "reason": x.reason,
                        "trigger": x.trigger,
                        "payload": x.payload,
                        "status": x.status,
                        "correlation_id": x.correlation_id,
                        "received_at": iso(x.received_at),
                        "processed_at": iso(x.processed_at),
                    }
                    for x in rows
                ],
            }

        return await kit.db(go)

    @r.patch("/inbox/{item_id}", tags=["handoff"])
    async def patch_inbox(item_id: int, body: InboxPatch) -> dict[str, str]:
        from datetime import UTC, datetime

        def go(s: Any) -> dict[str, str]:
            row = s.get(m.InboxItem, item_id)
            if row is None:
                raise KitError(404, "No such inbox item")
            row.status = body.status
            row.processed_at = datetime.now(UTC).replace(tzinfo=None) if body.status == "done" else None
            kit.audit(s, ACTOR, "inbox.update", item=item_id, status=body.status)
            return {"status": row.status}

        return await kit.db(go)

    @r.get("/outbox", tags=["handoff"])
    async def outbox(status: str | None = None) -> list[dict[str, Any]]:
        def go(s: Any) -> list[dict[str, Any]]:
            q = s.query(m.HandoffLog).order_by(m.HandoffLog.created_at.desc()).limit(200)
            if status:
                q = q.filter(m.HandoffLog.status == status)
            return [kit.handoff_view(x) for x in q.all()]

        return await kit.db(go)

    @a.post("/handoffs/{handoff_id}/approve", tags=["handoff"])
    async def approve(handoff_id: str) -> dict[str, Any]:
        return await kit.decide(handoff_id, True, ACTOR)

    @a.post("/handoffs/{handoff_id}/reject", tags=["handoff"])
    async def reject(handoff_id: str) -> dict[str, Any]:
        return await kit.decide(handoff_id, False, ACTOR)

    @a.get("/workspace", tags=["handoff"])
    async def workspace() -> dict[str, Any]:
        return await kit.db(kit.workspace_view)

    @a.get("/flow", tags=["handoff"])
    async def flow_view() -> dict[str, Any]:
        return await kit.db(kit.edges_view)

    # ---- settings and keys -------------------------------------------------------------------
    @a.get("/settings", tags=["settings"])
    async def get_settings() -> dict[str, Any]:
        return await kit.db(kit.settings_view)

    @a.put("/settings", tags=["settings"])
    async def put_settings(body: SettingsIn) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)

        def go(s: Any) -> dict[str, Any]:
            kit.update_settings(s, patch, ACTOR)
            return kit.settings_view(s)

        return await kit.db(go)

    @a.get("/secret", tags=["settings"])
    async def get_secret() -> dict[str, Any]:
        """Never the key itself: only whether one is stored and its last 4 characters."""
        return await kit.db(kit.secret_status)

    async def store(body: SecretIn, slot: str, rotate: bool) -> dict[str, Any]:
        key = body.api_key

        def go(s: Any) -> dict[str, Any]:
            kit.set_secret(s, key, slot=slot, actor=ACTOR, rotate=rotate)
            return kit.secret_status(s)

        return await kit.db(go)

    @a.put("/secret", tags=["settings"])
    async def put_secret(body: SecretIn) -> dict[str, Any]:
        return await store(body, "agent", False)

    @a.post("/secret/rotate", tags=["settings"])
    async def rotate_secret(body: SecretIn) -> dict[str, Any]:
        return await store(body, "agent", True)

    @a.delete("/secret", tags=["settings"])
    async def delete_secret() -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.delete_secret(s, slot="agent", actor=ACTOR)
            return kit.secret_status(s)

        return await kit.db(go)

    @a.put("/secret/shared", tags=["settings"])
    async def put_shared(body: SecretIn) -> dict[str, Any]:
        return await store(body, "shared", False)

    @a.delete("/secret/shared", tags=["settings"])
    async def delete_shared() -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.delete_secret(s, slot="shared", actor=ACTOR)
            return kit.secret_status(s)

        return await kit.db(go)

    @a.post("/secret/test", tags=["settings"])
    async def test_secret() -> dict[str, Any]:
        provider = await kit.db(kit.make_provider)
        if provider.is_mock:
            await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=True, mode="mock"))
            return {
                "ok": True,
                "mode": "mock",
                "message": "No key set, running in mock mode. Nothing was sent.",
            }
        try:
            await provider.ping()
        except ProviderError as exc:
            await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=False))
            failed = {"ok": False, "mode": "live", "message": redact(str(exc))}
            return failed | ({"kind": exc.kind} if hasattr(exc, "kind") else {})
        await kit.db(lambda s: kit.audit(s, ACTOR, "key.test", ok=True))
        reader = getattr(provider, "account", None)  # credits or limits, where the provider reports them
        credits = await reader() if reader else None
        done = {"ok": True, "mode": "live", "message": f"{provider.name} accepted the key for {provider.model}."}
        return done | ({"credits": credits} if credits else {})

    # ---- context -----------------------------------------------------------------------------
    @a.get("/context", tags=["context"])
    async def get_context() -> dict[str, Any]:
        return await kit.db(kit.context_view)

    @a.put("/context/draft", tags=["context"])
    async def put_draft(body: ContextPatch) -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.put_draft(s, body, ACTOR)
            return kit.context_view(s)

        return await kit.db(go)

    @a.delete("/context/draft", tags=["context"])
    async def discard_draft() -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.discard_draft(s, ACTOR)
            return kit.context_view(s)

        return await kit.db(go)

    @a.post("/context/publish", tags=["context"])
    async def publish() -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.publish(s, ACTOR)
            return kit.context_view(s)

        return await kit.db(go)

    @a.post("/context/rollback", tags=["context"])
    async def rollback(body: RollbackIn) -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            kit.rollback(s, body.version, ACTOR)
            return kit.context_view(s)

        return await kit.db(go)

    @a.get("/context/preview", tags=["context"])
    async def preview(draft: bool = False) -> dict[str, Any]:
        def go(s: Any) -> dict[str, Any]:
            text, version = kit.system_prompt(s, draft)
            return {"version": version, "system": text}

        return await kit.db(go)

    @a.get("/work-items", tags=["work"])
    async def work_items(status: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
        def go(s: Any) -> list[dict[str, Any]]:
            q = s.query(m.WorkItem).order_by(m.WorkItem.id.desc()).limit(100)
            if status:
                q = q.filter(m.WorkItem.status == status)
            if kind:
                q = q.filter(m.WorkItem.kind == kind)
            return [kit.work_item_view(x) for x in q.all()]

        return await kit.db(go)

    class WorkItemIn(BaseModel):
        kind: str = Field(min_length=1, max_length=40)
        title: str = Field(min_length=1, max_length=200)
        content: dict[str, Any] = Field(default_factory=dict)
        lead_id: str | None = Field(default=None, max_length=64)

    @a.post("/work-items", status_code=201, tags=["work"])
    async def create_item(body: WorkItemIn) -> dict[str, Any]:
        """A person saves a draft by hand (a template, an objection answer...). It still needs approval."""
        if body.kind not in kit.spec.manual_kinds:
            raise HTTPException(422, f"This agent does not take '{body.kind}' items by hand.")
        try:
            return await asyncio.to_thread(kit.save_work_item, body.kind, body.title, body.content, lead_id=body.lead_id)
        except ActionError as e:
            raise HTTPException(422, str(e)) from e

    @a.post("/work-items/{item_id}/approve", tags=["work"])
    async def approve_item(item_id: int) -> dict[str, Any]:
        return await kit.db(lambda s: kit.decide_work_item(s, item_id, True, ACTOR))

    @a.post("/work-items/{item_id}/reject", tags=["work"])
    async def reject_item(item_id: int) -> dict[str, Any]:
        return await kit.db(lambda s: kit.decide_work_item(s, item_id, False, ACTOR))

    @a.get("/audit", tags=["settings"])
    async def audit(limit: int = 100) -> list[dict[str, Any]]:
        def go(s: Any) -> list[dict[str, Any]]:
            rows = s.query(m.AuditLog).order_by(m.AuditLog.id.desc()).limit(min(max(limit, 1), 500)).all()
            return [
                {
                    "id": x.id,
                    "actor": x.actor,
                    "action": x.action,
                    "detail": x.detail,
                    "correlation_id": x.correlation_id,
                    "created_at": iso(x.created_at),
                }
                for x in rows
            ]

        return await kit.db(go)

    r.include_router(a)
    return r


def install(kit: AgentKit, app: FastAPI) -> None:
    """Adds the routes and the error handlers that keep keys out of every response."""
    app.include_router(build_router(kit))

    @app.exception_handler(KitError)
    async def kit_error(_: Request, exc: KitError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.exception_handler(RouteNotAllowed)
    async def route_error(_: Request, exc: RouteNotAllowed) -> JSONResponse:
        return JSONResponse(
            {"detail": str(exc), "code": "route_not_allowed", "allowed": exc.allowed}, status_code=422
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # The default handler echoes the rejected input, which could be an API key.
        errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(jsonable_encoder({"detail": errors}), status_code=422)
