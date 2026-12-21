"""Research Agent intake, validation, duplicate detection and sector batching."""

from typing import Any

import httpx
from app import models as m
from app.adapters.research import ResearchClient
from app.services import intake, operations, pipeline
from app.services.runner import Runner
from cargoflow_shared.events.models import Event, EventType
from conftest import SETTINGS, add_prospect, company, prospect_in, research_returning
from sqlalchemy import func, select
from sqlalchemy.orm import Session


async def test_research_event_creates_a_valid_prospect_with_a_draft(runner: Runner, session: Session) -> None:
    await runner.on_account_ready(
        Event(type=EventType.ACCOUNT_READY, source="research-agent", payload={"company_id": 7})
    )
    prospect = session.scalar(select(m.Prospect))
    assert prospect is not None
    assert (prospect.research_company_id, prospect.company_name, prospect.email) == (
        7,
        "Marina Freight",
        "priya@marinafreight.example",
    )
    assert prospect.sector == "Logistics" and prospect.sector_source == "research"
    assert prospect.intake_status == "valid"
    assert prospect.raw_research["decision_makers"][0]["name"] == "Priya Raman"  # source kept unchanged
    assert "Hiring two export executives" in (prospect.research_summary or "")
    assert [(e.kind, e.status) for e in prospect.emails] == [("initial", "pending_approval")]


async def test_redelivered_research_event_is_processed_once(runner: Runner, session: Session) -> None:
    event = Event(type=EventType.ACCOUNT_READY, source="research-agent", payload={"company_id": 7})
    await runner.on_account_ready(event)
    await runner.on_account_ready(event)
    assert session.scalar(select(func.count()).select_from(m.Prospect)) == 1
    assert session.scalar(select(func.count()).select_from(m.Email)) == 1


async def test_research_company_without_email_is_parked_for_review(engine, kit, session: Session) -> None:
    data = company(email=None, email_verified=False)
    runner = Runner(SETTINGS, engine=engine, kit=kit, research=research_returning(data))
    await runner.on_account_ready(
        Event(type=EventType.ACCOUNT_READY, source="research-agent", payload={"company_id": 7})
    )
    prospect = session.scalar(select(m.Prospect))
    assert prospect is not None and prospect.intake_status == "incomplete"
    assert "business email is missing" in prospect.validation_errors
    assert prospect.contact_name is None  # nothing invented
    assert prospect.emails == []


def web_company(**kw: Any) -> dict[str, Any]:
    """A real company as the Research Agent returns it: no decision makers, public contacts in `evidence`."""
    fields = {
        "email": {"value": "info@cityhospital.example", "status": "verified", "source_url": "https://cityhospital.example"},
        "phone": {"value": "+91 44 4000 1234", "status": "unverified", "source_url": None},
    }  # fmt: skip
    return {"id": 7, "name": "City Hospital", "city": "Chennai", "domain": "cityhospital.example", "phone": None,
            "source": "web", "review_status": "approved", "evidence": {"fields": fields},
            "enrichment": {"city": "Chennai", "business_type": "hospitals", "website": None},
            "decision_makers": [], "buying_signals": []} | kw  # fmt: skip


READY = Event(type=EventType.ACCOUNT_READY, source="research-agent", payload={"company_id": 7})
PASS = {"lead_id": "R-7", "payload": {"company_id": 7, "company": "City Hospital"}}


async def test_real_company_uses_its_published_contacts(engine, kit, session: Session) -> None:
    runner = Runner(SETTINGS, engine=engine, kit=kit, research=research_returning(web_company()))
    await runner.on_pass(PASS, None)
    p = session.scalar(select(m.Prospect))
    assert p is not None and p.intake_status == "valid"
    assert (p.email, p.phone, p.sector) == ("info@cityhospital.example", "+91 44 4000 1234", "Healthcare")
    assert p.contact_name is None and len(p.emails) == 1
    assert pipeline.research(p)["verified_email"] is True


async def test_real_company_waits_for_approval_then_arrives(engine, kit, session: Session) -> None:
    waiting = research_returning(web_company(review_status=None))
    runner = Runner(SETTINGS, engine=engine, kit=kit, research=waiting)
    await runner.on_account_ready(READY)
    assert session.scalar(select(func.count()).select_from(m.Prospect)) == 0
    runner.research = research_returning(web_company())
    await runner.on_pass(PASS, None)
    assert session.scalar(select(func.count()).select_from(m.Email)) == 1


async def test_import_skips_real_companies_not_approved(engine, kit, session: Session) -> None:
    runner = Runner(SETTINGS, engine=engine, kit=kit)

    row = {"id": 7, "company": "City Hospital", "result": "Enriched", "evidence": {}, "review_status": None}
    runner.research = research_returning({"items": [row], "total": 1})
    summary = await operations.import_research(runner, "tester")
    assert summary["imported"] == 0 and "Not approved" in summary["invalid"][0]["reason"]


async def test_import_reaches_older_companies_past_the_known_ones(engine, kit, session: Session) -> None:
    rows = [{"id": i, "company": f"Company {i}", "result": "Enriched"} for i in range(150, 0, -1)]
    rows[120]["result"] = "Duplicate"  # id 30: not a lead

    def api(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/results":
            page = int(request.url.params["page"])
            return httpx.Response(200, json={"items": rows[(page - 1) * 100 : page * 100], "total": len(rows)})
        i = int(request.url.path.rsplit("/", 1)[1])
        person = {"name": "Asha", "email": f"a{i}@c{i}.example", "email_verified": True}
        return httpx.Response(200, json={"id": i, "name": f"Company {i}", "source": "vibe", "decision_makers": [person]})

    for i in range(41, 151):  # the newest 110 are already here
        add_prospect(session, prospect_id=None, research_company_id=i, email=f"a{i}@c{i}.example")
    runner = Runner(SETTINGS, engine=engine, kit=kit,
                    research=ResearchClient("http://research.test", httpx.MockTransport(api)))  # fmt: skip
    summary = await operations.import_research(runner, "tester", limit=50)
    assert (summary["imported"], summary["already_known"], summary["invalid"]) == (39, 110, [])
    assert summary["more"] is False


async def test_long_import_answers_in_time_and_finishes_in_background(engine, kit, session: Session, monkeypatch) -> None:
    rows = [{"id": i, "company": f"Company {i}", "result": "Enriched"} for i in range(1, 9)]

    def api(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/results":
            return httpx.Response(200, json={"items": rows, "total": len(rows)})
        i = int(request.url.path.rsplit("/", 1)[1])
        person = {"name": "Asha", "email": f"a{i}@c{i}.example", "email_verified": True}
        return httpx.Response(200, json={"id": i, "name": f"Company {i}", "source": "vibe", "decision_makers": [person]})

    monkeypatch.setattr(operations, "IMPORT_WAIT_SECONDS", 0)
    runner = Runner(SETTINGS, engine=engine, kit=kit,
                    research=ResearchClient("http://research.test", httpx.MockTransport(api)))  # fmt: skip
    first = await operations.import_research(runner, "tester")
    task = runner.import_task
    await operations.import_research(runner, "tester")
    assert first["more"] is True and runner.import_task is task  # asking again joins the running import
    done = await task
    assert (done["imported"], done["more"]) == (8, False)
    assert session.scalar(select(func.count()).select_from(m.Prospect)) == 8


async def test_pass_is_retried_and_still_writes_the_draft(engine, kit, session: Session, monkeypatch) -> None:
    monkeypatch.setattr("app.services.runner.PASS_RETRY_SECONDS", (0, 0))
    runner = Runner(SETTINGS, engine=engine, kit=kit, research=research_returning(web_company()))
    draft, calls = runner.draft, []

    async def fails_once(prospect_id: int) -> int | None:
        calls.append(prospect_id)
        if len(calls) == 1:
            raise RuntimeError("deadlock")
        return await draft(prospect_id)

    monkeypatch.setattr(runner, "draft", fails_once)
    await runner.on_pass(PASS, None)
    assert len(calls) == 2
    assert session.scalar(select(func.count()).select_from(m.Prospect)) == 1
    assert session.scalar(select(func.count()).select_from(m.Email)) == 1


def test_validation_flags_missing_and_invalid_fields(session: Session) -> None:
    bad = add_prospect(session, prospect_id="T-2", email="not-an-email")
    assert (
        bad.intake_status == "incomplete" and "business email is not a valid address" in bad.validation_errors
    )
    phone = add_prospect(session, prospect_id="T-3", email="ok@phone.example", phone="123")
    assert phone.intake_status == "valid"  # a bad phone is kept for review but does not block email
    assert any("phone number is not valid" in p for p in phone.validation_errors)


def test_duplicate_by_email_is_recorded_but_not_processed(session: Session) -> None:
    first = add_prospect(session)
    second = add_prospect(session, prospect_id="T-9", company_name="Lotus Test Logistics Pvt Ltd")
    assert second.id != first.id
    assert second.intake_status == "duplicate" and second.duplicate_of_id == first.id


def test_duplicate_by_company_and_website(session: Session) -> None:
    first = add_prospect(session, website="https://www.lotustest.example")
    second = add_prospect(
        session, prospect_id="T-10", email="other@lotustest.example", website="lotustest.example/about"
    )
    assert second.intake_status == "duplicate" and second.duplicate_of_id == first.id


def test_same_source_id_returns_the_existing_record(session: Session) -> None:
    first, created = intake.receive(session, prospect_in())
    again, created_again = intake.receive(session, prospect_in(company_name="Changed"))
    assert (
        created
        and not created_again
        and again.id == first.id
        and again.company_name == "Lotus Test Logistics"
    )


def test_sector_identification() -> None:
    assert intake.identify_sector("e-commerce") == ("E-commerce", "research")
    assert intake.identify_sector("NVOCC") == ("Logistics", "research")
    assert intake.identify_sector(None, "Contract manufacturer of PCBs") == ("Electronics", "inferred")
    assert intake.identify_sector(None, "A company") == ("Unclassified", "unknown")
