"""Nurture: consent and approval before any send, replies stop the schedule, opt-outs are final."""

from datetime import timedelta

import pytest
from app import service
from app.db import Base
from app.kit import kit
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine

    async def fake_deliver(handoff_id: str):
        return {"id": handoff_id}

    kit.deliver = fake_deliver  # type: ignore[method-assign]
    monkeypatch.setattr(service, "in_hours", lambda at: True)
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def lead(c, lead_id="L1", **kw):
    return c.post("/nurture/leads", json={"lead_id": lead_id, "company": "Sample Co", "consent": True, **kw}).json()


def due(c, lead_id="L1"):
    """Makes the lead due now."""
    def go(s):
        r = s.query(service.NurtureLead).filter_by(lead_id=lead_id).one()
        r.next_send_at = service.now() - timedelta(minutes=1)

    kit.sync(go)


def approved_message(c, lead_id="L1", text="Checking in with a short update."):
    m = c.post("/nurture/messages", json={"lead_id": lead_id, "content": text})
    assert m.status_code == 201, m.text
    c.post(f"/agent/work-items/{m.json()['work_item_id']}/approve")
    return m.json()


def test_unapproved_message_is_not_sent(client):
    lead(client)
    client.post("/nurture/messages", json={"lead_id": "L1", "content": "Hello again"})
    due(client)
    r = client.post("/nurture/send-due").json()
    assert r["sent"] == [] and r["skipped"][0]["why"] == "no approved message"


def test_approved_message_to_consented_lead_is_sent_by_the_mock(client):
    lead(client)
    approved_message(client)
    due(client)
    r = client.post("/nurture/send-due").json()
    assert len(r["sent"]) == 1 and "MOCK" in r["adapter"]
    assert client.get("/nurture/leads").json()[0]["step"] == 1


def test_no_consent_no_send(client):
    lead(client, consent=None)
    approved_message(client)
    due(client)
    assert client.post("/nurture/send-due").json()["skipped"][0]["why"] == "no consent on record"


def test_outside_business_hours_nothing_is_sent(client, monkeypatch):
    lead(client)
    approved_message(client)
    due(client)
    monkeypatch.setattr(service, "in_hours", lambda at: False)
    assert client.post("/nurture/send-due").json()["skipped"][0]["why"] == "outside business hours"


def test_a_price_in_a_draft_is_refused(client):
    lead(client)
    r = client.post("/nurture/messages", json={"lead_id": "L1", "content": "It costs ₹5,000 a month"})
    assert r.status_code == 422


def test_opt_out_stops_sending_and_is_listed(client):
    lead(client)
    approved_message(client)
    client.post("/nurture/opt-out", json={"lead_id": "L1", "reason": "Not interested"})
    due(client)
    assert client.post("/nurture/send-due").json()["sent"] == []
    assert client.get("/nurture/opt-outs").json()[0]["reason"] == "Not interested"
    assert client.get("/nurture/leads").json()[0]["status"] == "opted_out"


def test_reply_goes_to_qualifier_and_stops_the_schedule(client):
    lead(client)
    r = client.post("/nurture/replies", json={"lead_id": "L1", "text": "Yes, tell me more about how it works"}).json()
    assert r["routed_to"] == "qualifier"
    assert client.get("/nurture/leads").json()[0]["status"] == "replied"
    assert [o["to"] for o in client.get("/outbox").json()] == ["qualifier"]


def test_reply_asking_for_a_demo_goes_to_handoff(client):
    lead(client)
    r = client.post("/nurture/replies", json={"lead_id": "L1", "text": "Can I get a demo?"}).json()
    assert r["routed_to"] == "handoff" and r["trigger"] == "asks_demo"


def test_stop_reply_is_an_opt_out_and_passes_nothing(client):
    lead(client)
    assert client.post("/nurture/replies", json={"lead_id": "L1", "text": "STOP"}).json()["routed_to"] == "opt_out"
    assert client.get("/outbox").json() == []


def test_inbox_items_become_leads_and_long_track_is_kept(client):
    def go(s):
        s.add(kit.m.InboxItem(handoff_id="h1", kind="normal", lead_id="Q1", from_agent="qualifier", reason="score below 40", payload={"track": "long_nurture", "company": "Slow Co"}, status="waiting", correlation_id="c"))

    kit.sync(go)
    row = client.get("/nurture/leads").json()[0]
    assert row["track"] == "long" and row["company"] == "Slow Co" and row["consent"] is None


def test_stats_count_real_rows(client):
    assert client.get("/nurture/stats").json()["leads"] == 0
    lead(client)
    s = client.get("/nurture/stats").json()
    assert s["leads"] == 1 and s["reply_rate"] is None
