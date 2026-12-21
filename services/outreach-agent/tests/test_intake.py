"""Research Agent intake, validation, duplicate detection and sector batching."""

from app import models as m
from app.services import intake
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
