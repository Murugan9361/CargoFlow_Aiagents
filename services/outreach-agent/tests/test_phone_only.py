"""A Research lead with a phone and no email: stored as phone only, never emailed, and its number is passed to the WhatsApp
Agent as data with consent "none". No WhatsApp message is created without consent. Fakes live here, in tests only."""

from app import models as m
from app.services import handoffs
from app.services.runner import Runner
from conftest import FakeKit, research_event
from sqlalchemy import select
from sqlalchemy.orm import Session

PHONE = "+91 44 4000 1234"


def phone_only(n: int = 9, **body):
    lead = {"email": None, "emails": [], "phone": PHONE, "phones": [
        {"kind": "main", "value": PHONE, "evidence": {"source_url": "https://lotustest.example/contact"}}]} | body
    return research_event(n, **lead)


def whatsapp_row(session: Session, prospect: m.Prospect) -> m.Handoff | None:
    session.expire_all()
    return session.scalar(select(m.Handoff).where(m.Handoff.prospect_id == prospect.id, m.Handoff.target == "whatsapp"))


async def test_a_phone_only_lead_is_stored_with_its_number_and_no_email(runner: Runner, session: Session) -> None:
    await runner.on_pass(phone_only(), None)
    p = session.scalar(select(m.Prospect))
    assert p.email is None and p.phone == PHONE and p.approval_status == "approved"
    assert p.intake_status == "incomplete" and "business email is missing" in p.validation_errors
    assert p.emails == []  # no email is drafted, so none can be sent
    assert p.whatsapp_permission is False


async def test_its_number_waits_to_go_to_whatsapp_as_data_with_no_consent(runner: Runner, session: Session) -> None:
    await runner.on_pass(phone_only(), None)
    p = session.scalar(select(m.Prospect))
    row = whatsapp_row(session, p)
    assert row is not None and row.status == "pending" and row.requested_by is None
    assert row.summary["phone"] == PHONE and row.summary["name"] == "Lotus Test Logistics"
    assert row.summary["opted_in"] is False and row.summary["consent_status"] == "none" and row.summary["data_only"] is True
    assert "data only" in row.detail and "no WhatsApp message" in row.detail


async def test_delivering_it_publishes_the_number_with_consent_none_and_creates_no_message(
    runner: Runner, session: Session, kit: FakeKit
) -> None:
    await runner.on_pass(phone_only(), None)
    assert await handoffs.deliver_pending(kit, runner.engine) == 1
    (event,) = [e for e in kit.published if e.payload.get("to") == "whatsapp"]
    sent = event.payload["payload"]
    assert sent["phone"] == PHONE and sent["opted_in"] is False and sent["consent_status"] == "none"
    p = session.scalar(select(m.Prospect))
    assert whatsapp_row(session, p).status in ("sent", "queued")
    assert session.scalar(select(m.Email)) is None  # Outreach created no email and no message of its own
    assert p.whatsapp_permission is False  # the passing of data is not consent


async def test_a_lead_delivered_twice_is_passed_once(runner: Runner, session: Session, kit: FakeKit) -> None:
    await runner.on_pass(phone_only(), None)
    await runner.on_pass(phone_only() | {"handoff_id": "h-9-again"}, None)
    await handoffs.deliver_pending(kit, runner.engine)
    await handoffs.deliver_pending(kit, runner.engine)
    assert len([e for e in kit.published if e.payload.get("to") == "whatsapp"]) == 1
    assert len(list(session.scalars(select(m.Handoff)))) == 1


async def test_a_lead_with_an_email_is_not_passed_to_whatsapp_by_intake(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(3), None)
    p = session.scalar(select(m.Prospect))
    assert p.email and whatsapp_row(session, p) is None  # only a number with nothing else to reach them by is passed on


async def test_a_submission_waiting_for_approval_passes_nothing_yet(runner: Runner, session: Session) -> None:
    await runner.on_pass(phone_only(approval_status="pending_approval", approved_by=None, approved_at=None,
                                    submitted_by="asha", submitted_at="2026-12-24T09:00:00"), None)
    p = session.scalar(select(m.Prospect))
    assert p.approval_status == "pending_approval" and whatsapp_row(session, p) is None


async def test_an_invalid_number_is_not_passed(runner: Runner, session: Session) -> None:
    await runner.on_pass(phone_only(9, phone="12", phones=[]), None)
    p = session.scalar(select(m.Prospect))
    assert whatsapp_row(session, p) is None


async def test_the_existing_whatsapp_route_still_needs_consent(runner: Runner, session: Session) -> None:
    await runner.on_pass(phone_only(), None)
    p = session.scalar(select(m.Prospect))
    assert handoffs.whatsapp_blockers(p) == ["no explicit WhatsApp permission recorded"]
