"""Manual hand-over, the morning briefing and win-back messages."""
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import models as m

from test_ai_intake import FakeModel, client, engine, model, say  # noqa: F401  (fixtures)


def lead(client: TestClient, phone: str = "9000016001", consent: bool = True) -> int:
    body = {"phone": phone, "name": "Asha Test", "opted_in": consent}
    return client.post("/leads", json=body).json()["conversation_id"]


def age(engine: Engine, conversation_id: int, hours: int) -> None:
    with Session(engine) as s, s.begin():
        s.get(m.Conversation, conversation_id).last_inbound_at = utcnow() - timedelta(hours=hours)


def test_calling_needs_consent_and_happens_once(client: TestClient, engine: Engine) -> None:
    cid = lead(client)
    url = f"/conversations/{cid}/pass"
    assert client.post(url, json={"to": "calling"}).status_code == 409
    assert client.post(url, json={"to": "calling", "confirmed": True}).status_code == 200
    assert client.post(url, json={"to": "calling", "confirmed": True}).status_code == 409
    assert client.post(url, json={"to": "handoff"}).status_code == 200
    with Session(engine) as s:
        assert len(s.scalars(select(m.OutboxEvent)).all()) == 2
    assert client.get("/progress").json()[0]["destination"] == "handoff"


def test_opted_out_lead_is_left_alone(client: TestClient) -> None:
    cid = lead(client)
    client.post("/webhook/mock", json={"phone": "9000016001", "text": "STOP"})
    assert client.post(f"/conversations/{cid}/pass", json={"to": "handoff"}).status_code == 409
    assert client.post(f"/winback/{cid}/send", json={"text": "hello"}).status_code == 409


def test_briefing_ranks_and_skips_unconsented(client: TestClient, model: FakeModel) -> None:
    lead(client, "9000016002", consent=False)
    cid = lead(client)
    model.answer = {"notes": [{"id": cid, "why": "Ready to talk.", "opening_line": "Only Rs 500 today"}]}
    data = client.post("/briefing").json()
    assert [x["id"] for x in data["leads"]] == [cid]
    assert data["ai"] is False and "Rs" not in data["leads"][0]["opening_line"]  # a price is never passed through
    model.answer = {"notes": [{"id": cid, "why": "Ready to talk.", "opening_line": "Hello Asha"}]}
    assert client.post("/briefing").json()["leads"][0]["opening_line"] == "Hello Asha"


def test_winback_drafts_then_sends_only_inside_24_hours(
    client: TestClient, engine: Engine, model: FakeModel
) -> None:
    say(client, "I ship spices")
    (cid,) = [x["id"] for x in client.get("/conversations").json()]
    assert client.get("/winback").json() == []  # just wrote
    age(engine, cid, 5)
    (quiet,) = client.get("/winback").json()
    assert quiet["can_send"] and quiet["quiet_hours"] == 5
    model.answer = {"text": "Still shipping spices? Reply STOP to opt out."}
    draft = client.post(f"/winback/{cid}/draft").json()
    assert draft["ai"] and client.post(f"/winback/{cid}/send", json={"text": draft["text"]}).status_code == 200
    assert client.get(f"/conversations/{cid}").json()["messages"][-1]["text"] == draft["text"]
    assert client.post(f"/winback/{cid}/send", json={"text": "Rs 900 offer"}).status_code == 409
    age(engine, cid, 30)
    assert client.post(f"/winback/{cid}/send", json={"text": "hello"}).status_code == 409


def test_message_draft_needs_consent_and_sends_nothing(client: TestClient, model: FakeModel) -> None:
    silent = lead(client, "9000016003", consent=False)
    assert client.post(f"/conversations/{silent}/message-draft").status_code == 409
    cid = lead(client)
    before = client.get(f"/conversations/{cid}").json()["messages"]
    model.answer = {"text": "Hello Asha, shall we talk about your shipment?"}
    assert client.post(f"/conversations/{cid}/message-draft").json()["text"].startswith("Hello Asha")
    assert client.get(f"/conversations/{cid}").json()["messages"] == before
