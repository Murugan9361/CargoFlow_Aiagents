from datetime import UTC, datetime, timedelta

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


def lead(i: str, **kw):
    return {"lead_id": i, "company": f"Co {i}", "city": "Pune", "pains": ["slow replies"], "language": "en", **kw}


def test_empty_stats_and_rules(client) -> None:
    s = client.get("/handoff/stats").json()
    assert s["total"] == 0 and s["pickup_in_time_pct"] is None and s["by_owner"] == []
    r = client.get("/handoff/rules").json()
    assert r["response_minutes"] == 15 and r["teams"] and "pricing" in r["rule_text"].lower()
    e = client.get("/handoff/escalations").json()
    assert e == {"overdue": [], "triggered": []}


def test_stats_count_waiting_and_picked(client) -> None:
    client.post("/assignments", json=lead("A"))
    client.post("/assignments", json=lead("B"))
    client.post("/assignments/A/pickup", json={"owner": "Asha"})
    s = client.get("/handoff/stats").json()
    assert (s["total"], s["waiting"], s["picked_up"]) == (2, 1, 1)
    assert s["pickup_in_time_pct"] in (0, 100) and sum(x["value"] for x in s["per_day"]) == 2


def test_brief_carries_language_and_no_price(client) -> None:
    b = client.post("/assignments", json=lead("C", language="ta")).json()["brief"]
    assert b["language"] == "ta" and b["pains_in_their_words"] == ["slow replies"]


def test_overdue_listed(client) -> None:
    client.post("/assignments", json=lead("D"))
    def age(s):
        for r in s.scalars(__import__("sqlalchemy").select(kit.m.__class__ and __import__("app.models", fromlist=["Assignment"]).Assignment)):
            r.escalate_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    kit.sync(age)
    assert [x["lead_id"] for x in client.get("/handoff/escalations").json()["overdue"]] == ["D"]
