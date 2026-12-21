import pytest
from app.db import Base
from app.kit import kit
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def test_empty_states(client) -> None:
    assert client.get("/closing/drafts").json() == []
    s = client.get("/closing/stats").json()
    assert s["total"] == 0 and s["approval_rate"] is None
    assert client.get("/closing/overview").json()["waiting"] == 0


def test_proposal_has_no_price_and_is_mock(client) -> None:
    r = client.post("/closing/proposals", json={"lead_id": "L1", "company": "Acme", "summary": "Wants a demo"})
    assert r.status_code == 201
    c = r.json()["content"]
    assert c["price"] == "To be added by the salesperson" and c["doc"]["mock"] is True
    assert r.json()["status"] == "draft"


def test_proposal_summary_with_price_is_refused(client) -> None:
    r = client.post("/closing/proposals", json={"lead_id": "L1", "company": "Acme", "summary": "Total Rs 50,000"})
    assert r.status_code == 422


def test_manual_kinds_and_approval(client) -> None:
    ok = client.post("/agent/work-items", json={"kind": "objection", "title": "Too slow", "content": {"answer": "We start in a week."}})
    assert ok.status_code == 201
    assert client.post("/agent/work-items", json={"kind": "report", "title": "x"}).status_code == 422
    assert client.post("/agent/work-items", json={"kind": "template", "title": "T", "content": {"body": "Price is $99"}}).status_code == 422
    client.post("/agent/work-items", json={"kind": "followup", "title": "Nudge", "content": {"body": "Checking in."}})
    assert len(client.get("/closing/drafts").json()) == 1
    client.post(f"/agent/work-items/{ok.json()['id']}/approve")
    s = client.get("/closing/stats").json()
    assert s["approved"] == 1 and s["approval_rate"] == 100 and s["waiting"] == 1
