"""H1 to H7: team routing, brief, Slack and demo slot, deadlines, escalation, the lead's message, no double assignment."""

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from app import rules, service
from app.db import Base
from app.kit import kit
from app.main import app
from app.models import Assignment
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

IST = ZoneInfo("Asia/Kolkata")
WED_10_00 = datetime(2026, 12, 16, 10, 0, tzinfo=IST)  # a working day
WED_19_30 = datetime(2026, 12, 16, 19, 30, tzinfo=IST)
SAT_11_00 = datetime(2026, 12, 19, 11, 0, tzinfo=IST)

LEAD = {
    "lead_id": "L-100",
    "company": "Kaveri Freight Forwarders",
    "contact": {"name": "Arun Kumar", "role": "MD", "phone": "+919840012345"},
    "city": "Chennai",
    "state": "Tamil Nadu",
    "score": 82,
    "score_reasons": ["Forwarder MD", "Excel and Tally pain", "Starts in 2 months"],
    "pains": ["We track every job file in Excel and lose shipments"],
    "recording_link": "https://calls.example/rec/100",
    "next_step": "Demo call on Thursday",
}


@pytest.fixture
def cfg(monkeypatch):
    config = copy.deepcopy(rules.load_config())
    config["teams"]["chennai"]["members"] = ["Priya", "Karthik"]
    config["teams"]["national"]["members"] = ["Rahul", "Sneha", "Vikram"]
    monkeypatch.setattr(rules, "load_config", lambda: config)
    return config


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def lead(**changes):
    return service.LeadIn.model_validate({**LEAD, **changes})


def test_H1_chennai_and_tamil_nadu_go_to_the_chennai_team(cfg, client) -> None:
    for i, (city, state) in enumerate([("Chennai", None), ("Tuticorin", None), ("Coimbatore", "Tamil Nadu"), (None, "Tamil Nadu")]):
        got = service.assign(kit, lead(lead_id=f"tn-{i}", city=city, state=state), now=WED_10_00)
        assert got["team"] == "chennai" and got["owner"] in ("Priya", "Karthik"), (city, state)


def test_H1_other_leads_go_round_robin_across_the_national_team(cfg, client) -> None:
    owners = [
        service.assign(kit, lead(lead_id=f"n-{i}", city="Mumbai", state="Maharashtra"), now=WED_10_00)["owner"]
        for i in range(4)
    ]
    assert owners == ["Rahul", "Sneha", "Vikram", "Rahul"]


def test_H1_a_chennai_lead_does_not_use_up_a_national_turn(cfg, client) -> None:
    service.assign(kit, lead(lead_id="a", city="Mumbai", state="Maharashtra"), now=WED_10_00)
    service.assign(kit, lead(lead_id="b"), now=WED_10_00)  # Chennai
    assert service.assign(kit, lead(lead_id="c", city="Nhava Sheva", state="Maharashtra"), now=WED_10_00)["owner"] == "Sneha"


def test_H1_with_no_members_listed_no_name_is_invented(client) -> None:
    got = service.assign(kit, lead(), now=WED_10_00)
    assert got["owner"] is None and got["team"] == "chennai"
    assert "salesperson's name" in got["lead_message"]


def test_H2_the_brief_has_everything_the_salesperson_needs(cfg, client) -> None:
    brief = service.assign(kit, lead(), now=WED_10_00)["brief"]
    assert brief["company"] == "Kaveri Freight Forwarders"
    assert brief["contact"]["name"] == "Arun Kumar" and brief["contact"]["phone"] == "+919840012345"
    assert brief["score"] == 82 and brief["score_reasons"] == LEAD["score_reasons"]
    assert brief["pains_in_their_words"] == LEAD["pains"]
    assert brief["recording_link"] == "https://calls.example/rec/100" and brief["next_step"] == "Demo call on Thursday"


def test_H2_what_is_missing_says_so_and_a_price_in_their_words_is_removed(cfg, client) -> None:
    got = service.assign(
        kit, service.LeadIn(lead_id="thin", pains=["Your rate of Rs 5,000 per container is too high"]), now=WED_10_00
    )
    brief = got["brief"]
    assert brief["company"] == brief["recording_link"] == brief["next_step"] == "not provided"
    assert brief["score_reasons"] == ["not provided"] and "5,000" not in str(brief)
    assert "[amount removed]" in brief["pains_in_their_words"][0]


def test_H3_a_slack_alert_and_a_demo_slot_are_held_and_mocked(cfg, client) -> None:
    got = service.assign(kit, lead(), now=WED_10_00)
    alert = got["slack_alerts"][0]
    assert alert["mock"] is True and alert["sent"] is False and "Kaveri" in alert["text"] and "Priya" in alert["text"]
    slot = got["demo_slot"]
    assert slot["status"].startswith("held") and slot["start"] < slot["end"]
    start = datetime.fromisoformat(slot["start"]).astimezone(IST)
    assert start.weekday() < 5 and 10 <= start.hour < 19


def test_H4_a_lead_at_10_00_on_a_working_day_gets_15_minutes(cfg, client) -> None:
    got = service.assign(kit, lead(), now=WED_10_00)
    assert datetime.fromisoformat(got["deadline_at"]).astimezone(IST) == datetime(2026, 12, 16, 10, 15, tzinfo=IST)
    assert "within 15 minutes" in got["lead_message"]


def test_H4_a_lead_at_19_30_gets_10_30_the_next_working_day(cfg, client) -> None:
    got = service.assign(kit, lead(), now=WED_19_30)
    assert datetime.fromisoformat(got["deadline_at"]).astimezone(IST) == datetime(2026, 12, 17, 10, 30, tzinfo=IST)
    assert "by 10:30 the next working day" in got["lead_message"]


def test_H4_a_weekend_lead_waits_for_monday_and_a_friday_evening_lead_too(cfg, client) -> None:
    assert datetime.fromisoformat(service.assign(kit, lead(lead_id="s"), now=SAT_11_00)["deadline_at"]).astimezone(IST) == datetime(2026, 12, 21, 10, 30, tzinfo=IST)
    fri_evening = datetime(2026, 12, 18, 19, 30, tzinfo=IST)
    assert datetime.fromisoformat(service.assign(kit, lead(lead_id="f"), now=fri_evening)["deadline_at"]).astimezone(IST) == datetime(2026, 12, 21, 10, 30, tzinfo=IST)


def test_H4_a_lead_too_close_to_closing_time_does_not_get_a_deadline_after_closing(cfg, client) -> None:
    late = datetime(2026, 12, 16, 18, 50, tzinfo=IST)
    assert datetime.fromisoformat(service.assign(kit, lead(), now=late)["deadline_at"]).astimezone(IST).hour == 10


async def test_H5_no_pickup_in_30_minutes_alerts_the_sales_head_once(cfg, client) -> None:
    service.assign(kit, lead(), now=WED_10_00)
    assert await service.check_escalations(kit, now=datetime(2026, 12, 16, 10, 29, tzinfo=IST)) == []
    done = await service.check_escalations(kit, now=datetime(2026, 12, 16, 10, 31, tzinfo=IST))
    assert [d["status"] for d in done] == ["escalated"]
    assert done[0]["slack_alerts"][-1]["channel"] == "#sales-head"
    assert await service.check_escalations(kit, now=datetime(2026, 12, 16, 11, 30, tzinfo=IST)) == []  # only once


async def test_H5_a_picked_up_lead_is_never_escalated(cfg, client) -> None:
    service.assign(kit, lead(), now=WED_10_00)
    service.pickup(kit, "L-100", now=datetime(2026, 12, 16, 10, 5, tzinfo=IST))
    assert await service.check_escalations(kit, now=datetime(2026, 12, 16, 12, 0, tzinfo=IST)) == []


async def test_H5_an_after_hours_lead_is_not_escalated_overnight(cfg, client) -> None:
    service.assign(kit, lead(), now=WED_19_30)
    assert await service.check_escalations(kit, now=datetime(2026, 12, 16, 23, 0, tzinfo=IST)) == []
    assert len(await service.check_escalations(kit, now=datetime(2026, 12, 17, 10, 31, tzinfo=IST))) == 1


def test_H6_the_lead_is_told_the_salesperson_and_when(cfg, client) -> None:
    msg = service.assign(kit, lead(), now=WED_10_00)["lead_message"]
    assert "Priya" in msg and "within 15 minutes" in msg
    ta = service.assign(kit, lead(lead_id="ta", language="ta"), now=WED_10_00)["lead_message"]
    assert "Karthik" in ta and "within 15 minutes" in ta  # Tamil wording is UNVERIFIED


def test_H7_the_same_lead_is_never_assigned_twice(cfg, client) -> None:
    first = service.assign(kit, lead(), now=WED_10_00)
    again = service.assign(kit, lead(city="Mumbai", state="Maharashtra"), now=WED_19_30)
    assert again["already_assigned"] is True and (again["owner"], again["team"]) == (first["owner"], first["team"])
    assert again["deadline_at"] == first["deadline_at"] and len(again["slack_alerts"]) == 1
    with Session(kit._engine) as s:
        assert s.scalar(select(func.count(Assignment.id))) == 1
    assert service.assign(kit, lead(lead_id="next"), now=WED_10_00)["owner"] == "Karthik"  # the turn was not used up


def test_H7_the_http_endpoints_work_and_asking_twice_is_safe(cfg, client) -> None:
    r1 = client.post("/assignments", json=LEAD)
    r2 = client.post("/assignments", json=LEAD)
    assert r1.status_code == r2.status_code == 200 and r2.json()["already_assigned"] is True
    assert len(client.get("/assignments").json()) == 1
    assert client.post("/assignments/L-100/pickup", json={"owner": "Priya"}).json()["status"] == "picked_up"
    assert client.post("/assignments/L-100/pickup").status_code == 409
    assert client.post("/assignments/nope/pickup").status_code == 404
    assert client.post("/assignments", json={"company": "x"}).status_code == 422


async def test_H1_a_pass_from_the_qualifier_assigns_the_lead_on_arrival(cfg, client) -> None:
    pass_ = {"to": "handoff", "handoff_id": "h-1", "lead_id": "Q-1", "from": "qualifier", "kind": "normal",
             "reason": "Score 82", "payload": {"company": "Tuticorin CHA", "city": "Tuticorin", "score": 82}}  # fmt: skip
    from cargoflow_shared.events import Event, EventType

    await kit.on_event(Event(type=EventType.LEAD_HANDOFF, source="qualifier-agent", idempotency_key="handoff:h-1",
                             correlation_id="c-1", payload=pass_))  # fmt: skip
    got = client.get("/assignments").json()
    assert [(a["lead_id"], a["team"]) for a in got] == [("Q-1", "chennai")]
    assert got[0]["brief"]["next_step"] == "Score 82"  # the reason of the pass, since no next step was sent


def test_H3_the_chat_action_assigns_and_never_invents_an_owner(client) -> None:
    out = client.post("/assignments", json={"lead_id": "chat-1", "city": "Mumbai"}).json()
    assert out["owner"] is None and out["brief"]["company"] == "not provided"
