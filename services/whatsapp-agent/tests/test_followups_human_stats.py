from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.db import Base
from app.main import app
from app.services import followups

NOON_IST = datetime(2026, 12, 17, 6, 30)  # naive UTC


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


def say(client: TestClient, text: str) -> dict:
    response = client.post("/webhook/mock", json={"phone": "9876543210", "text": text})
    assert response.status_code == 200, response.text
    return response.json()


def silent_for(engine: Engine, hours: float, now: datetime = NOON_IST) -> None:
    with Session(engine) as session, session.begin():
        session.execute(update(m.Conversation).values(last_inbound_at=now - timedelta(hours=hours)))


def nudges(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.scalars(select(m.Message.text).where(m.Message.sender == "followup").order_by(m.Message.id)))


@pytest.mark.parametrize(("hours", "expected"), [(1.9, 0), (2.1, 1), (23.9, 1), (24.1, 0)])
def test_only_due_inside_the_window(client: TestClient, engine: Engine, hours: float, expected: int) -> None:
    say(client, "Hi")
    silent_for(engine, hours)
    assert followups.queue_due(engine, NOON_IST) == expected


def test_followup_repeats_the_unanswered_question(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    say(client, "42")
    silent_for(engine, 3)
    followups.queue_due(engine, NOON_IST)
    assert nudges(engine)[0].endswith("2. How do you track them today?")


def test_two_at_most_and_not_twice_for_the_same_delay(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    silent_for(engine, 3)
    assert followups.queue_due(engine, NOON_IST) == 1
    assert followups.queue_due(engine, NOON_IST) == 0
    silent_for(engine, 21)
    assert followups.queue_due(engine, NOON_IST) == 1
    assert followups.queue_due(engine, NOON_IST) == 0


def test_no_burst_after_downtime(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    silent_for(engine, 22)
    assert followups.queue_due(engine, NOON_IST) == 1
    assert len(nudges(engine)) == 1


def test_a_reply_resets_the_count(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    silent_for(engine, 22)
    followups.queue_due(engine, NOON_IST)
    say(client, "42")
    with Session(engine) as session:
        assert session.scalar(select(m.Conversation.followups_sent)) == 0


@pytest.mark.parametrize(("utc_hour", "expected"), [(3, 0), (4, 1), (15, 1), (16, 0), (20, 0)])
def test_quiet_hours(client: TestClient, engine: Engine, utc_hour: int, expected: int) -> None:
    now = datetime(2026, 12, 17, utc_hour, 0)
    say(client, "Hi")
    silent_for(engine, 3, now)
    assert followups.queue_due(engine, now) == expected


@pytest.mark.parametrize("texts", [["Hi", "STOP"], ["Hi", "talk to a person"], ["Hi", "1", "2", "3", "yes"], ["Hi", "1", "2", "3", "no"]])
def test_no_followup_once_the_chat_is_over(client: TestClient, engine: Engine, texts: list[str]) -> None:
    for text in texts:
        say(client, text)
    silent_for(engine, 3)
    assert followups.queue_due(engine, NOON_IST) == 0


def test_demo_followup_endpoint_respects_the_cap(client: TestClient) -> None:
    url = f"/webhook/mock/conversations/{say(client, 'Hi')['id']}/follow-up"
    assert [client.post(url).status_code for _ in range(3)] == [200, 200, 409]


def test_human_reply_takes_over(client: TestClient) -> None:
    conversation_id = say(client, "Hi")["id"]
    response = client.post(f"/conversations/{conversation_id}/reply", json={"text": "This is Priya from sales"})
    assert response.status_code == 200
    assert response.json()["state"] == "handed_off"
    last = response.json()["messages"][-1]
    assert (last["sender"], last["status"]) == ("human", "sent")
    assert say(client, "42")["messages"][-1]["sender"] == "lead"  # the agent stays silent


def test_no_human_reply_to_an_opted_out_lead(client: TestClient) -> None:
    conversation_id = say(client, "STOP")["id"]
    assert client.post(f"/conversations/{conversation_id}/reply", json={"text": "hello"}).status_code == 409


def test_no_human_reply_outside_24_hours(client: TestClient, engine: Engine) -> None:
    conversation_id = say(client, "Hi")["id"]
    with Session(engine) as session, session.begin():
        session.execute(update(m.Conversation).values(last_inbound_at=datetime(2020, 1, 1)))
    assert client.post(f"/conversations/{conversation_id}/reply", json={"text": "hello"}).status_code == 409


def test_human_reply_validation(client: TestClient) -> None:
    assert client.post("/conversations/999/reply", json={"text": "hello"}).status_code == 404
    assert client.post("/conversations/999/reply", json={"text": "   "}).status_code == 422


def test_switched_off_saves_but_does_not_reply(client: TestClient, engine: Engine) -> None:
    assert client.get("/settings").json() == {"enabled": True}
    client.put("/settings", json={"enabled": False})
    data = say(client, "Hi")
    assert data["state"] == "new"
    assert [x["sender"] for x in data["messages"]] == ["lead"]
    client.put("/settings", json={"enabled": True})
    assert say(client, "Hello?")["state"] == "trucks"


def test_switched_off_still_honours_stop_and_sends_no_followups(client: TestClient, engine: Engine) -> None:
    say(client, "Hi")
    client.put("/settings", json={"enabled": False})
    silent_for(engine, 3)
    assert followups.queue_due(engine, NOON_IST) == 0
    assert say(client, "STOP")["state"] == "opted_out"


def test_stats(client: TestClient) -> None:
    assert client.get("/stats").json()["response_rate"] is None
    for text in ["Hi", "42", "calls", "now", "yes"]:
        say(client, text)
    client.post("/webhook/mock", json={"phone": "9876500000", "text": "Hi"})
    stats = client.get("/stats").json()
    assert stats["response_rate"] == 50
    assert stats["calls_requested"] == 1
    assert stats["active_chats"] == 1
    assert stats["opt_outs"] == 0
    assert len(stats["sent_per_day"]) == 7
    assert stats["sent_per_day"][-1]["count"] > 0
