import asyncio
import hashlib
import hmac
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app import models as m
from app.adapters import MockProvider
from app.adapters.meta import MetaProvider
from app.db import Base
from app.public import create_app
from app.services import conversations, followups, human

SECRET, TOKEN, NUMBER = "app-secret", "verify-me", "111"


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine) -> TestClient:
    return TestClient(create_app(SECRET, TOKEN, NUMBER, engine))


def deliver(client: TestClient, value: dict[str, Any], secret: str = SECRET) -> int:
    raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{
        "field": "messages", "value": {"metadata": {"phone_number_id": NUMBER}, **value}}]}]}).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/webhooks/meta", content=raw, headers={"X-Hub-Signature-256": signature}).status_code


def text(body: str, message_id: str = "wamid.1", **sender: str) -> dict[str, Any]:
    sender = sender or {"from": "919876543210"}
    return {"messages": [{**sender, "id": message_id, "type": "text", "text": {"body": body}}]}


def rows(engine: Engine, model: Any) -> list[Any]:
    with Session(engine) as session:
        return list(session.scalars(select(model).order_by(model.id)))


def test_verification(client: TestClient) -> None:
    params = {"hub.mode": "subscribe", "hub.challenge": "12345", "hub.verify_token": TOKEN}
    response = client.get("/webhooks/meta", params=params)
    assert (response.status_code, response.text) == (200, "12345")
    assert client.get("/webhooks/meta", params={**params, "hub.verify_token": "wrong"}).status_code == 403


def test_bad_or_missing_signature_stores_nothing(client: TestClient, engine: Engine) -> None:
    assert deliver(client, text("Hi"), secret="wrong") == 401
    assert client.post("/webhooks/meta", json={}).status_code == 401
    assert rows(engine, m.Conversation) == []


@pytest.mark.parametrize("path", ["/conversations", "/settings", "/stats", "/demo", "/docs", "/webhook/mock"])
def test_nothing_else_is_exposed(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_text_message_queues_the_greeting(client: TestClient, engine: Engine) -> None:
    value = {**text("Hi"), "contacts": [{"wa_id": "919876543210", "profile": {"name": "Senthil M"}}]}
    assert deliver(client, value) == 200
    [conv] = rows(engine, m.Conversation)
    assert (conv.provider, conv.state, conv.name) == ("meta", "trucks", "Senthil M")
    assert [x.status for x in rows(engine, m.Message)] == ["received", "pending", "pending"]


def test_meta_retry_is_ignored(client: TestClient, engine: Engine) -> None:
    deliver(client, text("Hi"))
    deliver(client, text("Hi"))
    assert len(rows(engine, m.Message)) == 3


def test_other_business_numbers_are_ignored(client: TestClient, engine: Engine) -> None:
    assert deliver(client, {**text("Hi"), "metadata": {"phone_number_id": "999"}}) == 200
    assert rows(engine, m.Conversation) == []


def test_reactions_are_ignored(client: TestClient, engine: Engine) -> None:
    deliver(client, {"messages": [{"from": "919876543210", "id": "r1", "type": "reaction"}]})
    assert rows(engine, m.Conversation) == []


def test_voice_note_goes_to_a_human(client: TestClient, engine: Engine) -> None:
    deliver(client, {"messages": [{"from": "919876543210", "id": "a1", "type": "audio", "audio": {"id": "x"}}]})
    [event] = rows(engine, m.OutboxEvent)
    assert event.payload["reason"] == "unsupported_message"


def test_lead_without_a_phone_number(client: TestClient, engine: Engine) -> None:
    for i, body in enumerate(["Hi", "42", "calls", "now", "yes"]):
        deliver(client, text(body, f"wamid.{i}", from_user_id="IN.abc123"))
    [event] = rows(engine, m.OutboxEvent)
    assert event.type == "handoff.requested"
    assert event.payload["phone"] is None
    assert event.payload["whatsapp_id"] == "IN.abc123"


def test_delivery_failure_is_recorded(client: TestClient, engine: Engine) -> None:
    deliver(client, text("Hi"))
    with Session(engine) as session, session.begin():
        session.execute(update(m.Message).where(m.Message.id == 2).values(status="sent", provider_message_id="wamid.out"))
    deliver(client, {"statuses": [{"id": "wamid.out", "status": "failed"}]})
    assert rows(engine, m.Message)[1].status == "failed"


def provider(handler: Any) -> MetaProvider:
    return MetaProvider("token", NUMBER, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(("to", "field"), [("919876543210", "to"), ("IN.abc123", "recipient")])
def test_send_request(to: str, field: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    assert asyncio.run(provider(handler).send_text(to, "hello")) == "wamid.out"
    assert str(seen[0].url) == "https://graph.facebook.com/v27.0/111/messages"
    assert seen[0].headers["authorization"] == "Bearer token"
    assert json.loads(seen[0].content)[field] == to


@pytest.mark.parametrize(("status", "code", "retryable"), [
    (500, 1, True), (429, 4, True), (401, 190, True), (400, 130429, True), (400, 100, False), (400, 131047, False),
])
def test_error_classification(status: int, code: int, retryable: bool) -> None:
    client = provider(lambda _: httpx.Response(status, json={"error": {"code": code}}))
    with pytest.raises(AdapterError) as caught:
        asyncio.run(client.send_text("919876543210", "hello"))
    assert isinstance(caught.value, RetryableAdapterError) == retryable


class Failing(MockProvider):
    name = "meta"

    def __init__(self, error: Exception) -> None:
        self.error, self.calls = error, 0

    async def send_text(self, to: str, text: str) -> str:
        self.calls += 1
        raise self.error


def test_temporary_failure_waits_before_retrying(engine: Engine) -> None:
    conversations.receive(engine, "919876543210", None, "Hi", "1", provider="meta")
    failing = Failing(RetryableAdapterError("busy"))
    asyncio.run(conversations.send_pending(engine, failing))
    asyncio.run(conversations.send_pending(engine, failing))
    assert failing.calls == 1
    first = rows(engine, m.Message)[1]
    assert (first.status, first.attempts) == ("pending", 1)


def test_permanent_failure_is_not_retried(engine: Engine) -> None:
    conversations.receive(engine, "919876543210", None, "Hi", "1", provider="meta")
    failing = Failing(AdapterError("bad number"))
    asyncio.run(conversations.send_pending(engine, failing))
    asyncio.run(conversations.send_pending(engine, failing))
    assert failing.calls == 2  # each of the two greeting messages tried once
    assert [x.status for x in rows(engine, m.Message)] == ["received", "failed", "failed"]


def test_demo_chats_are_never_messaged_through_meta(engine: Engine) -> None:
    conversation_id = conversations.receive(engine, "919876543210", None, "Hi", "1")
    failing = Failing(AssertionError("must not be called"))
    asyncio.run(conversations.send_pending(engine, failing))
    assert failing.calls == 0
    assert not followups.queue_now(engine, conversation_id, provider="meta")
    with pytest.raises(human.NotAllowed):
        human.reply(engine, conversation_id, "hello", provider="meta")


def test_real_lead_does_not_inherit_a_demo_chat(engine: Engine) -> None:
    conversations.receive(engine, "919876543210", "Sample", "STOP", "1")
    conversations.receive(engine, "919876543210", None, "Hi", "2", provider="meta")
    [conv] = rows(engine, m.Conversation)
    assert (conv.provider, conv.state, conv.name) == ("meta", "trucks", None)
