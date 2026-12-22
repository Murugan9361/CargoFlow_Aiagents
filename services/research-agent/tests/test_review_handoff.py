"""Approve and reject, and the rule that only approved research results ever reach Outreach."""

import time as _time
from datetime import datetime

import pytest
from fakeredis import FakeAsyncRedis
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.db import Base
from app.kit import kit
from app.main import app
from app.services.runner import Runner
from cargoflow_shared.agent_kit import AgentKit, AgentSpec
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import EventType
from conftest import FakeModel, make_settings


def evidence(name, email):
    """What a verified organisation looks like in the database: the official site confirmed the name,
    and the email came from that site, with the page it was read from."""
    page = "https://example.in/contact"

    def field(value, status="verified"):
        return {"status": status, "value": value, "source_url": page} if value else {"status": "not_found", "value": None, "source_url": None}

    return {
        "checked_at": "2026-12-16T06:00:00+00:00",
        "searched_city": "Chennai",
        "fields": {
            "company_name": field(name), "website": field("https://example.in/"), "location": field("Chennai"),
            "email": field(email), "phone": field(None),
        },
    }


def company(session, number, name, category="hospitals", status="Enriched", email="info@example.in"):
    session.add(
        m.CompanyFound(
            id=number,
            run_id=1,
            source="web",
            external_id=name,
            name=name,
            city="Chennai",
            domain="example.in",
            found_at=datetime(2026, 12, 16, 6, 0),
            extra=evidence(name, email),
        )
    )
    session.flush()
    session.add(m.CompanyEnrichment(company_id=number, business_type=category, website="https://example.in/"))
    session.add(m.ResearchResult(company_id=number, run_id=1, status=status))


@pytest.fixture
def rig(tmp_path):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(m.ResearchRun(id=1, trigger="manual", status="completed", adapter_mode="web"))
        session.flush()
        company(session, 1, "Kaveri Hospital")
        company(session, 2, "Vaigai College", "colleges", "Needs review")
        company(session, 3, "Palar Freight", "logistics companies")
        company(session, 4, "Silent Hotel", "hotels", "Needs review", email=None)
        company(session, 5, "Kaveri Hospital Copy", status="Duplicate")
        session.commit()
    redis = FakeAsyncRedis()
    old = (kit._engine, kit._redis, app.state.runner)
    kit._engine, kit._redis = engine, redis
    kit.make_provider = lambda s: FakeModel()  # tests only: the app has no fake model
    app.state.runner = Runner(make_settings(), engine=engine)
    with TestClient(app) as client:
        # The service's retry loop makes its first pass on the one shared test connection right at startup.
        # Let it finish, so it cannot cut into a test's own first statement.
        _time.sleep(0.4)
        yield client, engine, redis
    kit._engine, kit._redis, app.state.runner = old
    del kit.make_provider
    engine.dispose()


def published(client, redis) -> list[dict]:
    """Every pass actually published for Outreach."""
    import json

    async def read():
        stream = EventBus(redis, "t", prefix=kit.bus_prefix).stream(EventType.LEAD_HANDOFF)
        events = [json.loads(fields[b"event"]) for _, fields in await redis.xrange(stream)]
        return [e["payload"] for e in events if e["payload"]["to"] == "outreach"]

    return client.portal.call(read)


def send(client, *ids):
    return client.post("/outreach", json={"company_ids": list(ids)}).json()


def chat_session(client, lead):
    return client.post("/chat/sessions", json={"title": "t", "lead_id": lead}).json()["id"]


def generic_handoff(client, lead, **extra):
    sid = chat_session(client, lead)
    return client.post(f"/chat/sessions/{sid}/handoff", json={"to": "outreach", "reason": "x", **extra})


def test_approve_and_reject_record_who_and_when(rig) -> None:
    client, *_ = rig
    approved = client.post("/results/1/approve").json()
    # Approving is what sends the lead: one click, one pass.
    assert (approved["review_status"], approved["reviewed_by"], approved["handoff"]) == ("approved", "owner", "sent")
    assert approved["reviewed_at"].endswith("Z") and approved["message"] == "Approved. 1 lead sent to the Outreach Agent."
    assert client.post("/results/1/reject").status_code == 409  # already with Outreach
    assert client.post("/results/3/reject").json()["review_status"] == "rejected"
    assert client.get("/companies/3").json()["review_status"] == "rejected"


@pytest.mark.parametrize("number,code", [(4, 409), (5, 409), (99, 404)], ids=["no-contact", "duplicate", "unknown"])
def test_what_cannot_be_approved(rig, number, code) -> None:
    client, *_ = rig
    assert client.post(f"/results/{number}/approve").status_code == code


@pytest.mark.parametrize("number", [1, 2, 3], ids=["hospital", "college-needs-review", "logistics"])
def test_an_approved_lead_of_any_kind_is_sent_with_its_details(rig, number) -> None:
    client, _, redis = rig
    client.post(f"/results/{number}/approve")
    assert send(client, number) == [{"id": number, "sent": True, "status": "sent", "detail": None}]
    (passed,) = published(client, redis)
    assert passed["lead_id"] == f"R-{number}" and passed["payload"]["approved_by"] == "owner"
    payload = passed["payload"]
    assert payload["email"] == "info@example.in" and payload["details"] == f"/companies/{number}"
    assert payload["verification"]["status"] in ("Enriched", "Needs review") and "sources" in payload


def test_sending_twice_makes_one_pass(rig) -> None:
    client, _, redis = rig
    client.post("/results/1/approve")
    send(client, 1, 1)
    send(client, 1)
    assert len(published(client, redis)) == 1


def test_a_sent_lead_cannot_be_rejected(rig) -> None:
    client, *_ = rig
    client.post("/results/1/approve")
    send(client, 1)
    assert client.post("/results/1/reject").status_code == 409


@pytest.mark.parametrize("decision", ["reject", None], ids=["rejected", "not-reviewed"])
def test_an_unapproved_lead_cannot_be_sent_by_any_route(rig, decision) -> None:
    client, _, redis = rig
    if decision:
        client.post(f"/results/1/{decision}")
    (row,) = send(client, 1)
    assert not row["sent"] and "cannot be sent" in row["detail"]
    # The generic endpoint, even when the caller claims it was approved.
    refused = generic_handoff(client, "R-1", payload={"approved_by": "owner", "company": "Kaveri Hospital"})
    assert refused.status_code == 422 and "cannot be sent" in refused.json()["detail"]
    # The chat.
    body = client.post(f"/chat/sessions/{chat_session(client, 'R-1')}/messages", json={"content": "-> outreach"}).text
    assert "event: route_rejected" in body and "event: handoff" not in body
    assert published(client, redis) == []


@pytest.mark.parametrize("lead", ["WORK-ABC123", "R-99", "R-", "R-1x", "1"])
def test_a_made_up_lead_id_reaches_nobody(rig, lead) -> None:
    client, _, redis = rig
    client.post("/results/1/approve")
    assert generic_handoff(client, lead).status_code == 422
    assert [p["lead_id"] for p in published(client, redis)] == ["R-1"]  # only the real approval was sent


def test_chat_and_the_generic_endpoint_send_an_approved_lead_with_database_facts(rig) -> None:
    client, _, redis = rig
    client.post("/results/1/approve")
    client.post("/results/3/approve")
    assert generic_handoff(client, "R-1", payload={"company": "Injected Name"}).status_code == 200
    body = client.post(f"/chat/sessions/{chat_session(client, 'R-3')}/messages", json={"content": "-> outreach"}).text
    assert "event: handoff" in body
    assert [p["payload"]["company"] for p in published(client, redis)] == ["Kaveri Hospital", "Palar Freight"]


def test_a_queued_pass_is_dropped_if_the_lead_is_no_longer_approved(rig) -> None:
    """Retries and /agent/handoffs/{id}/approve publish through the same check."""
    client, engine, redis = rig
    with Session(engine) as session:
        session.add(
            kit.m.HandoffLog(
                id="old",
                lead_id="R-1",
                from_agent="research",
                to_target="outreach",
                kind="normal",
                mode="auto",
                status="pending_delivery",
                reason="queued earlier",
                payload={},
                correlation_id="c",
            )
        )
        session.commit()
    client.portal.call(kit.flush_undelivered)
    with Session(engine) as session:
        assert session.scalar(select(kit.m.HandoffLog.status)) == "rejected"
    assert published(client, redis) == []


def test_when_the_connection_needs_approval_the_send_button_is_that_approval(rig) -> None:
    client, _, redis = rig
    client.put("/agent/settings", json={"edge_modes": {"research>outreach": "needs_approval"}})
    client.post("/results/1/approve")
    assert send(client, 1)[0]["status"] == "sent" and len(published(client, redis)) == 1


def test_rejecting_cancels_a_pass_still_waiting_for_approval(rig) -> None:
    client, _, redis = rig
    client.put("/agent/settings", json={"edge_modes": {"research>outreach": "needs_approval"}})
    client.portal.call(kit.decide_result, 1, "approved", "owner")  # the decision alone, without the send
    waiting = generic_handoff(client, "R-1").json()
    assert waiting["status"] == "pending_approval"
    assert client.post("/results/1/reject").status_code == 200
    assert client.post(f"/agent/handoffs/{waiting['id']}/approve").status_code == 409
    assert published(client, redis) == []


def test_recent_rows_show_the_decision_and_the_handoff(rig) -> None:
    client, *_ = rig
    client.post("/results/1/approve")
    send(client, 1)
    client.post("/results/3/reject")
    rows = {
        r["id"]: (r["review_status"], r["handoff"])
        for r in client.get("/recent", params={"from": "2026-12-16", "to": "2026-12-17", "mode": "web"}).json()
    }
    assert rows[1] == ("approved", "sent") and rows[3] == ("rejected", None) and rows[2] == (None, None)


def test_the_outreach_inbox_receives_approved_leads_only(rig) -> None:
    """Integration: a real Outreach-side kit, unchanged, consumes what was published."""
    client, _, redis = rig

    class OutreachBase(DeclarativeBase):
        pass

    spec = AgentSpec(agent_id="outreach", service="outreach-agent", name="Outreach Agent", prompt_dir=None)
    inbox_engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    outreach = AgentKit(spec, OutreachBase, engine=inbox_engine, redis=redis)
    OutreachBase.metadata.create_all(inbox_engine)
    client.post("/results/1/approve")
    client.post("/results/2/reject")
    send(client, 1, 2, 3)

    async def consume():
        bus = EventBus(redis, "outreach-agent", prefix=kit.bus_prefix)
        await bus.subscribe([EventType.LEAD_HANDOFF])
        await bus.consume_once({EventType.LEAD_HANDOFF: outreach.on_event})

    client.portal.call(consume)
    with Session(inbox_engine) as session:
        assert [i.lead_id for i in session.scalars(select(outreach.m.InboxItem))] == ["R-1"]


def test_recent_rows_carry_website_contacts_and_what_blocks_approval(rig) -> None:
    client, *_ = rig
    params = {"from": "2026-12-16", "to": "2026-12-17", "mode": "web"}
    rows = {r["id"]: r for r in client.get("/recent", params=params).json()}
    assert (rows[1]["website"], rows[1]["email"], rows[1]["phone"]) == ("https://example.in/", "info@example.in", None)
    assert rows[1]["blocked_reason"] is None
    assert "no email or phone" in rows[4]["blocked_reason"] and "Duplicate" in rows[5]["blocked_reason"]
