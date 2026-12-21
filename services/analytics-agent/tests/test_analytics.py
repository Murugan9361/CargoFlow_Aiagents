"""Funnel, lost leads, fix list and the weekly report, with the other agents mocked."""

import pytest
from app import analytics
from app.db import Base
from app.kit import kit
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


def ob(to, lead, status="sent", reason="r", at="2030-01-01T00:00:00"):
    return {"to": to, "lead_id": lead, "status": status, "reason": reason, "created_at": at}


BOXES = {
    "research": [ob("outreach", f"L{i}") for i in range(10)],
    "ad": [],
    "outreach": [ob("whatsapp", f"L{i}") for i in range(6)],
    "whatsapp": [ob("calling", f"L{i}") for i in range(3)],
    "calling": [ob("qualifier", "L0"), ob("nurture", "L1", reason="no consent")],
    "qualifier": [ob("handoff", "L0", status="pending_delivery")],
    "handoff": None,
    "nurture": [],
    "closing": [],
}


@pytest.fixture
def client(monkeypatch):
    async def fake():
        return BOXES

    monkeypatch.setattr(analytics, "fetch_outboxes", fake)
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def test_funnel_counts_and_conversion(client):
    f = client.get("/analytics/funnel").json()
    by = {s["stage"]: s for s in f["stages"]}
    assert by["research"]["leads"] == 10 and by["outreach"]["leads"] == 10
    assert by["whatsapp"]["leads"] == 6 and by["whatsapp"]["conversion_pct"] == 60.0
    assert by["qualifier"]["leads"] == 1
    assert f["biggest_drop"]["stage"] == "qualifier"
    assert "handoff" in f["unavailable"]
    assert by["handoff"]["leads"] is None  # unavailable, never zero


def test_lost_lists_only_what_agents_reported(client):
    d = client.get("/analytics/lost").json()
    assert d["total"] == 1 and d["rows"][0]["lead_id"] == "L1" and d["rows"][0]["reason"] == "no consent"


def test_fix_list_cites_numbers_and_ranks(client):
    items = client.get("/analytics/fixes").json()
    assert items[0]["severity"] == "high" and "%" in items[0]["numbers"]
    assert any("waiting" in i["numbers"] for i in items)
    assert any("Not reachable" in i["numbers"] for i in items)


def test_ab_is_honestly_empty(client):
    assert client.get("/analytics/ab").json() == {"tests": [], "message": "No A/B tests recorded yet."}


def test_report_needs_approval_then_mock_posts(client):
    r = client.post("/analytics/report").json()
    assert r["kind"] == "report" and r["status"] == "draft" and "Weekly funnel report" in r["content"]["text"]
    assert client.post(f"/analytics/report/{r['id']}/post").status_code == 409
    assert client.post(f"/agent/work-items/{r['id']}/approve").status_code == 200
    done = client.post(f"/analytics/report/{r['id']}/post").json()
    assert done["status"] == "done" and done["content"]["mock"] is True and "MOCK" in done["content"]["note"]


def test_manual_report_with_a_price_is_refused(client):
    ok = client.post("/agent/work-items", json={"kind": "fix", "title": "Call earlier", "content": {"text": "Call within 5 minutes"}})
    assert ok.status_code == 201
    bad = client.post("/agent/work-items", json={"kind": "report", "title": "x", "content": {"text": "Offer at ₹5000"}})
    assert bad.status_code == 422
    assert client.post("/agent/work-items", json={"kind": "draft", "title": "x", "content": {}}).status_code == 422
