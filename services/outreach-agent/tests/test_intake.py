"""Research Agent intake: a lead exists only if a complete Research hand-off created it. Plus validation,
duplicate detection and sector batching."""

from typing import Any

import pytest
from app import models as m
from app.services import intake, origin, pipeline
from app.services.runner import Runner
from conftest import SETTINGS, add_prospect, prospect_in, research_event, origin_of
from sqlalchemy import func, select
from sqlalchemy.orm import Session


def count(session: Session, model: Any) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(model)) or 0


def refusals(session: Session) -> list[m.Activity]:
    session.expire_all()
    return list(session.scalars(select(m.Activity).where(m.Activity.action == "lead.rejected")))


# ---- a genuine hand-off becomes exactly one lead -------------------------------------------------------


async def test_research_event_creates_one_lead_with_its_origin_and_a_draft(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(7, organisation="City Hospital", organisation_type="hospitals",
                                        email="info@cityhospital.example", website="https://cityhospital.example",
                                        city="Chennai"), "cid-7")  # fmt: skip
    p = session.scalar(select(m.Prospect))
    assert p is not None
    assert (p.research_company_id, p.company_name, p.email, p.sector) == (
        7, "City Hospital", "info@cityhospital.example", "Healthcare")  # fmt: skip
    assert p.intake_status == "valid" and p.contact_name is None  # nothing invented
    proof = p.research_origin
    assert proof["source"] == "research" and proof["handoff_id"] == "h-7" and proof["run_id"] == 7
    assert proof["idempotency_key"] == "research-lead:7" and proof["approved_by"] == "owner"
    assert proof["evidence"]["sources"][0]["url"].endswith("/contact")
    assert origin.is_genuine(proof)
    assert [(e.kind, e.status) for e in p.emails] == [("initial", "pending_approval")]
    assert pipeline.research(p)["run_id"] == 7 and pipeline.research(p)["genuine"] is True


async def test_the_lead_page_says_where_it_came_from(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(8, run_id=73, approved_by="admin", approved_at="2026-12-23T09:00:00"), None)
    p = session.scalar(select(m.Prospect))
    assert origin.line(p.research_origin) == "From Research run 73, approved by admin on 23 Dec"
    assert origin.line({"source": "research", "handoff_id": "x"}) == (
        "From the Research Agent, but its record is incomplete: kept, not trusted")
    assert origin.line(None) is None


async def test_redelivered_event_makes_no_second_lead(runner: Runner, session: Session) -> None:
    event = research_event(7)
    await runner.on_pass(event, None)
    await runner.on_pass(event, None)
    assert count(session, m.Prospect) == 1 and count(session, m.Email) == 1 and refusals(session) == []


async def test_same_company_with_a_new_event_id_is_still_one_lead(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(7), None)
    await runner.on_pass(research_event(7) | {"handoff_id": "h-7-again"}, None)
    assert count(session, m.Prospect) == 1


async def test_phone_only_lead_is_kept_for_review_with_no_email_draft(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(9, email=None, emails=[], phone="+91 44 4000 1234",
                                        phones=[{"kind": "main", "value": "+91 44 4000 1234",
                                                 "evidence": {"source_url": "https://lotustest.example/contact"}}]), None)  # fmt: skip
    p = session.scalar(select(m.Prospect))
    assert p is not None and p.intake_status == "incomplete" and p.phone == "+91 44 4000 1234"
    assert "business email is missing" in p.validation_errors and p.emails == []


# ---- anything else is refused, and the reason is logged for the Events page ----------------------------


@pytest.mark.parametrize(
    ("label", "event", "reason"),
    [
        ("no run id", research_event(1, run_id=None), "run_id"),
        ("run id zero", research_event(1, run_id=0), "run_id"),
        ("no approver", research_event(1, approved_by=None), "approval"),
        ("no approval time", research_event(1, approved_at=None), "approval"),
        ("no evidence", research_event(1, sources=[]), "sources"),
        ("no idempotency key", research_event(1, idempotency_key=None), "idempotency_key"),
        ("not verified", research_event(1, verified=False), "not marked verified"),
        ("no organisation", research_event(1, organisation=None), "organisation"),
        ("no contact at all", research_event(1, email=None, emails=[], phone=None, phones=[]), "no email and no phone"),
        ("no event id", research_event(1) | {"handoff_id": None}, "no Research event id"),
        ("another agent", research_event(1) | {"from": "whatsapp"}, "not from the Research Agent"),
        ("a person typed it", research_event(1) | {"from": "admin"}, "not from the Research Agent"),
        ("no sender", {k: v for k, v in research_event(1).items() if k != "from"}, "unknown source"),
        ("empty payload", research_event(1) | {"payload": {}}, "no lead data"),
        ("payload not an object", research_event(1) | {"payload": "Lotus Logistics"}, "no lead data"),
    ],
)  # fmt: skip
async def test_incomplete_or_foreign_events_are_refused_and_logged(
    runner: Runner, session: Session, label: str, event: dict[str, Any], reason: str
) -> None:
    await runner.on_pass(event, None)
    assert count(session, m.Prospect) == 0 and count(session, m.Email) == 0, label
    [row] = refusals(session)
    assert reason in row.detail["reason"], (label, row.detail)
    assert row.detail["handoff_id"] == event.get("handoff_id")


async def test_a_refused_event_shows_in_events_with_its_reason(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(1, run_id=None), None)
    shown = [e for e in pipeline.events(session, SETTINGS) if e["type"] == "refused"]
    assert len(shown) == 1 and shown[0]["lead_id"] is None and shown[0]["detail"].startswith("Lead refused:")


def test_the_intake_function_itself_refuses_a_lead_without_an_origin(session: Session) -> None:
    for proof in (None, {}, {"source": "csv", "handoff_id": "x"}, origin.read(research_event(1))[1] | {"run_id": None}):
        with pytest.raises(ValueError):
            intake.receive(session, prospect_in(), origin=proof)
    assert count(session, m.Prospect) == 0


def test_a_submission_pending_approval_is_a_valid_origin_but_not_an_approval(session: Session) -> None:
    _, proof = origin.read(research_event(1, approved_by=None, approved_at=None, approval_status="pending_approval",
                                          submitted_by="owner", submitted_at="2026-12-23T08:00:00"))  # fmt: skip
    assert origin.is_genuine(proof) and proof["approval_status"] == "pending_approval"
    assert origin.line(proof) == "From Research run 7, submitted by owner on 23 Dec"


async def test_pass_is_retried_and_still_writes_the_draft(runner: Runner, session: Session, monkeypatch) -> None:
    monkeypatch.setattr("app.services.runner.PASS_RETRY_SECONDS", (0, 0))
    draft, calls = runner.draft, []

    async def fails_once(prospect_id: int) -> int | None:
        calls.append(prospect_id)
        if len(calls) == 1:
            raise RuntimeError("deadlock")
        return await draft(prospect_id)

    monkeypatch.setattr(runner, "draft", fails_once)
    await runner.on_pass(research_event(7), None)
    assert len(calls) == 2
    assert count(session, m.Prospect) == 1 and count(session, m.Email) == 1


# ---- the startup check ---------------------------------------------------------------------------------


def test_startup_check_passes_when_every_lead_has_a_research_origin(session: Session) -> None:
    add_prospect(session)
    add_prospect(session, company_name="Second Hospital", email="b@second.example")
    origin.check_startup(session)  # does not raise


def test_startup_check_fails_loudly_for_a_lead_with_no_research_origin(session: Session) -> None:
    add_prospect(session)
    session.add(m.Prospect(company_name="Made Up Pvt Ltd", email="x@madeup.example", lead_source="csv_upload"))
    session.commit()
    with pytest.raises(origin.ForeignLeads) as error:
        origin.check_startup(session)
    assert "1 lead(s)" in str(error.value) and "did not come from the Research Agent" in str(error.value)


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
    first, created = intake.receive(session, prospect_in(), origin=origin_of(1))
    again, created_again = intake.receive(session, prospect_in(company_name="Changed"), origin=origin_of(1))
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
