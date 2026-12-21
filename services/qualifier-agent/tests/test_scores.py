"""Scoring through the API: profile scorecard, routing, history, inbox marking."""

import pytest
from app.db import Base
from app.kit import kit
from app.main import app
from cargoflow_shared.agent_kit.actions import score_limits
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


def full() -> dict[str, int]:
    return dict(score_limits())


def test_rules_show_scorecard_and_bands(client: TestClient) -> None:
    r = client.get("/qualifier/rules").json()
    assert sum(f["weight"] for f in r["scorecard"]) == 100
    assert [x["to"] for x in r["routes"]] == ["handoff", "nurture", "nurture"]


def test_empty_states(client: TestClient) -> None:
    assert client.get("/scores").json() == []
    s = client.get("/scores/stats").json()
    assert s["total"] == 0 and s["average"] is None and s["waiting"] == 0


def test_high_score_goes_to_handoff_and_low_to_long_nurture(client: TestClient) -> None:
    hi = client.post("/scores", json={"lead_id": "L1", "factors": full()})
    assert hi.status_code == 201 and hi.json()["total"] == 100 and hi.json()["route"] == "handoff"
    lo = client.post("/scores", json={"lead_id": "L2", "factors": {}}).json()
    assert lo["total"] == 0 and lo["route"] == "nurture" and lo["track"] == "long_nurture"
    out = client.get("/outbox").json()
    assert {o["to"] for o in out} == {"handoff", "nurture"}


def test_history_lists_previous_totals(client: TestClient) -> None:
    client.post("/scores", json={"lead_id": "L1", "factors": {}})
    client.post("/scores", json={"lead_id": "L1", "factors": full()})
    rows = client.get("/scores").json()
    assert rows[0]["total"] == 100 and rows[0]["previous"] == [0]
    assert client.get("/scores/stats").json()["total"] == 2


def test_unknown_factor_or_too_many_points_refused(client: TestClient) -> None:
    assert client.post("/scores", json={"lead_id": "L", "factors": {"nope": 1}}).status_code == 422
    k, cap = next(iter(score_limits().items()))
    assert client.post("/scores", json={"lead_id": "L", "factors": {k: cap + 1}}).status_code == 422
    assert client.get("/scores").json() == []


def test_waiting_inbox_item_is_marked_done(client: TestClient) -> None:
    from sqlalchemy.orm import Session

    with Session(kit._engine) as s:
        s.add(kit.m.InboxItem(handoff_id="h1", lead_id="L9", from_agent="calling", kind="normal", reason="x",
                              payload={}, correlation_id="c"))
        s.commit()
    assert client.get("/scores/stats").json()["waiting"] == 1
    client.post("/scores", json={"lead_id": "L9", "factors": full()})
    assert client.get("/scores/stats").json()["waiting"] == 0


def test_route_and_override_need_a_score_first(client):
    assert client.post("/scores/route", json={"lead_id": "nobody", "to": "handoff"}).status_code == 404
    assert client.post("/scores/override", json={"lead_id": "nobody", "new_total": 50, "reason": "because"}).status_code == 404
