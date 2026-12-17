import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.db import Base
from app.main import app
from app.services import conversations, worker


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(app.state, "engine", lambda: engine)
    return TestClient(app)


def say(client: TestClient, text: str, **extra: str) -> dict:
    response = client.post("/webhook/mock", json={"phone": "9876543210", "text": text, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def events(engine: Engine) -> list[m.OutboxEvent]:
    with Session(engine) as session:
        return list(session.scalars(select(m.OutboxEvent)))


def test_full_conversation_requests_a_call(client: TestClient, engine: Engine) -> None:
    for text in ["Hi", "10 to 50", "Phone calls", "This month"]:
        say(client, text)
    assert events(engine) == []
    data = say(client, "Yes, call me")
    assert data["state"] == "call_requested"
    assert data["answers"] == {"trucks": "10 to 50", "tracking": "Phone calls", "timing": "This month"}
    assert all(x["status"] == "sent" for x in data["messages"] if x["direction"] == "out")
    [event] = events(engine)
    assert event.type == "call.requested"
    assert event.payload["phone"] == "919876543210"

    say(client, "ok")  # a second yes must not request a second call
    assert len(events(engine)) == 1


def test_handoff_event(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    assert say(client, "How much is it?")["state"] == "handed_off"
    [event] = events(engine)
    assert (event.type, event.payload["reason"]) == ("handoff.requested", "question")


def test_webhook_redelivery_is_ignored(client: TestClient) -> None:
    first = say(client, "Hi", message_id="wamid.1")
    assert say(client, "Hi", message_id="wamid.1") == first


def test_invalid_phone(client: TestClient) -> None:
    assert client.post("/webhook/mock", json={"phone": "abc", "text": "hi"}).status_code == 422


def test_read_endpoints(client: TestClient) -> None:
    conversation_id = say(client, "வணக்கம்")["id"]
    assert client.get("/conversations").json()[0]["language"] == "ta"
    assert len(client.get(f"/conversations/{conversation_id}").json()["messages"]) == 3
    assert client.get("/conversations/999").status_code == 404
    assert client.get("/stats").json()["messages"] == {"in": 1, "out": 2}
    assert client.get("/demo").status_code == 200


def test_delete_my_data(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    say(client, "talk to a person")
    assert conversations.delete_person(engine, "+91 98765 43210") == 1
    with Session(engine) as session:
        for model in (m.Conversation, m.Message, m.OutboxEvent):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_outbox_retries_until_published(client: TestClient, engine: Engine) -> None:
    say(client, "talk to a person")

    class Bus:
        def __init__(self, fail: bool) -> None:
            self.fail, self.sent = fail, []

        async def publish(self, event: object) -> None:
            if self.fail:
                raise ConnectionError
            self.sent.append(event)

    with pytest.raises(ConnectionError):
        asyncio.run(worker.publish_pending(engine, Bus(fail=True)))
    assert events(engine)[0].published_at is None
    bus = Bus(fail=False)
    asyncio.run(worker.publish_pending(engine, bus))
    asyncio.run(worker.publish_pending(engine, bus))
    assert len(bus.sent) == 1
