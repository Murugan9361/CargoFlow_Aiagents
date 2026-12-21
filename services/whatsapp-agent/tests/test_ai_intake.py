"""AI replies (with a fake model), lead intake, and passing requests to other agents."""
import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from cargoflow_shared.llm.providers import Completion, Usage

from app import models as m
from app.db import Base
from app.kit import kit
from app.main import app
from app.services import brain
from app.services.passing import pass_on


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(app.state, "engine", lambda: engine)
    monkeypatch.setattr(kit, "_engine", engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine) -> TestClient:
    return TestClient(app)


class FakeModel:
    name, model, is_mock = "openai", "fake", False

    def __init__(self) -> None:
        self.answer: dict = {"reply": "What would you like to ship?"}
        self.fail, self.calls = False, 0

    async def complete(self, *, system, messages, schema, max_tokens) -> Completion:
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return Completion(schema.model_validate(self.answer), Usage(10, 5))


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(kit, "resolve_key", lambda s: ("key", "agent"))
    monkeypatch.setattr(kit, "make_provider", lambda s: fake)
    return fake


def say(client: TestClient, text: str) -> dict:
    response = client.post("/webhook/mock", json={"phone": "9000009999", "text": text})
    assert response.status_code == 200, response.text
    return response.json()


def out(data: dict) -> list[str]:
    return [x["text"] for x in data["messages"] if x["direction"] == "out"]


def test_ai_replies_and_saves_details(client: TestClient, model: FakeModel) -> None:
    model.answer = {"reply": "When do you want to start?", "requirement": "garments", "route": "to Dubai",
                    "budget": "5 lakh", "interest_level": "high"}
    data = say(client, "I ship garments to Dubai, budget 5 lakh")
    assert out(data) == ["Hello, I am CargoFlow's AI assistant. When do you want to start?"]
    assert data["answers"]["budget"] == "5 lakh" and data["lead"]["interest_level"] == "high"
    assert data["state"] == "timing"


def test_no_call_unless_the_lead_said_so(client: TestClient, model: FakeModel) -> None:
    model.answer = {"reply": "Noted.", "wants_call": True}
    assert say(client, "I ship spices")["state"] != "call_requested"
    assert say(client, "please don't call me")["state"] != "call_requested"
    assert say(client, "yes, call me")["state"] == "call_requested"


def test_price_in_ai_reply_is_never_sent(client: TestClient, model: FakeModel) -> None:
    model.answer = {"reply": "It costs Rs 5000."}
    data = say(client, "tell me more")
    assert data["state"] == "handed_off" and not any("5000" in x for x in out(data))


def test_two_unanswered_questions_hand_over(client: TestClient, model: FakeModel) -> None:
    model.answer = {"reply": "A colleague will confirm.", "answered": False}
    assert say(client, "Do you have cold storage?")["state"] != "handed_off"
    assert say(client, "Is it insured?")["state"] == "handed_off"


def test_rules_do_not_wait_for_the_model(client: TestClient, model: FakeModel) -> None:
    assert say(client, "What is the price?")["state"] == "handed_off"
    assert model.calls == 0


def test_script_takes_over_when_the_model_fails(client: TestClient, model: FakeModel) -> None:
    model.fail = True
    assert out(say(client, "Hi"))[-1] == "1. What would you like to ship?"


def test_duplicate_lead_from_two_agents(client: TestClient, engine: Engine) -> None:
    first = client.post("/leads", json={"phone": "90000 01111", "source": "ad", "opted_in": True}).json()
    second = client.post(
        "/leads", json={"phone": "+91 9000001111", "source": "outreach", "email": "a@b.test"}).json()
    assert (first["duplicate"], first["intro_queued"]) == (False, True)
    assert (second["duplicate"], second["intro_queued"]) == (True, False)
    with Session(engine) as s:
        [conv] = s.scalars(select(m.Conversation)).all()
        assert conv.lead["sources"] == ["ad", "outreach"] and conv.lead["email"] == "a@b.test"
        assert len(s.scalars(select(m.Message)).all()) == 2


def test_no_consent_no_message(client: TestClient, engine: Engine) -> None:
    assert client.post("/leads", json={"phone": "9000002222"}).json()["intro_queued"] is False
    with Session(engine) as s:
        assert s.scalars(select(m.Message)).all() == []


def test_lead_handed_over_by_the_ad_agent(engine: Engine) -> None:
    asyncio.run(kit.spec.on_received(
        {"lead_id": "L7", "from": "ad", "payload": {"phone": "9000003333", "opted_in": True}}, None))
    with Session(engine) as s:
        [conv] = s.scalars(select(m.Conversation)).all()
        assert conv.lead["lead_id"] == "L7" and conv.state == "trucks"


def test_requests_reach_calling_and_handoff_once(client: TestClient, engine: Engine) -> None:
    say(client, "talk to a person")
    with Session(engine) as s:
        row = s.scalars(select(m.OutboxEvent)).one()
    asyncio.run(pass_on(row))
    asyncio.run(pass_on(row))
    with Session(engine) as s:
        [entry] = s.scalars(select(kit.m.HandoffLog)).all()
        assert (entry.to_target, entry.trigger) == ("handoff", "asks_person")


def test_follow_up_refusal_is_respected(client: TestClient, engine: Engine, model: FakeModel) -> None:
    model.answer = {"reply": "Understood.", "followup_consent": False}
    say(client, "no reminders please")
    with Session(engine) as s:
        assert s.scalars(select(m.Conversation)).one().followups_sent == 99
    assert brain.consented_to_call("no") is False
