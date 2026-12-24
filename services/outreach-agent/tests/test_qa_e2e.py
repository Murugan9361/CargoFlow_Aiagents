"""QA suite: the Outreach Agent end to end, case by case (QA1 ... QA12 follow the test plan).

Rules kept here: fictitious prospects only (reserved .example addresses, or a mock-only domain that no mailer ever
contacts); no real email: a recording / failing mailer that never opens a connection (with sending off nothing is sent);
other agents mocked (FakeKit, httpx MockTransport); every simulated inbound reply or event is marked as a test
(source "manual" with "[QA simulated]" text, or source "dsn"/"tracking_integration" with "[QA simulated]" evidence).
Time-driven work runs on a controlled clock, never by waiting.
"""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from app import models as m
from app.adapters import Delivery, NotSent, OutgoingEmail, Rejected, Uncertain
from app.services import drafting, emails, handoffs, intake, sending
from app.services.runner import Runner
from cargoflow_shared.db import utcnow
from conftest import SETTINGS, FakeKit, RecordingMailer, handoff_returning, origin_of, real, research_event
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

CONFIRM = {"confirm": True}
QA = "[QA simulated]"
# Mock-only domain: used only with RecordingMailer / failing mailers, never with a real SMTP connection.
MOCK_DOMAIN = "qa-mock-only.co.in"

FIVE = [
    dict(prospect_id="QA-1", company_name="Lotus Logistics", contact_name="Asha Verma", sector="Logistics",
         email="asha@lotuslogistics.example", location="Pune", research_summary="Freight forwarder, 2 branches."),
    dict(prospect_id="QA-2", company_name="Marigold Home Stores", contact_name="Rahul Menon", sector="Retail",
         email="rahul@marigoldhome.example", location="Kochi", research_summary="Home goods retail chain."),
    dict(prospect_id="QA-3", company_name="GreenTech Manufacturing", contact_name="Divya Rao", sector="Manufacturing",
         email="divya@greentechmfg.example", location="Coimbatore", research_summary="Makes solar mounting frames."),
    dict(prospect_id="QA-4", company_name="SkyLine Healthcare", contact_name="Imran Shaikh", sector="Healthcare",
         email="imran@skylinehealth.example", location="Mumbai", research_summary="Chain of diagnostic labs."),
    dict(prospect_id="QA-5", company_name="Prime Retail Solutions", contact_name="Neha Gupta", sector="Retail",
         email="neha@primeretail.example", location="Delhi", research_summary="Retail store fit-outs."),
]  # fmt: skip


# Repeat emails (re-engagement) need recorded contact eligibility; the fictitious QA leads carry it.
for _lead in FIVE:
    _lead.update(email_permission=True, consent_note="QA fixture: fictitious lead, permission recorded for the test")

# ---- helpers ------------------------------------------------------------------------------------------------


async def receive_five(runner: Runner) -> dict[str, int]:
    ids = {}
    for n, data in enumerate(FIVE, start=1):
        pid, created = await runner.receive(intake.ProspectIn(**data), origin_of(n))
        assert created
        ids[data["company_name"]] = pid
    return ids


def prospect(session: Session, name: str) -> m.Prospect:
    session.expire_all()
    return session.scalars(select(m.Prospect).where(m.Prospect.company_name == name)).one()


class FailingMailer:
    """A mock SMTP server that fails in a chosen way. It never opens a connection."""

    name = "smtp"

    def __init__(self, error: Exception) -> None:
        self.error, self.calls = error, 0

    def send(self, email: OutgoingEmail) -> Delivery:
        self.calls += 1
        raise self.error


# ---- QA1: Research Agent lead integration ---------------------------------------------------------------


async def test_QA1_kit_pass_from_research_is_received(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(5, organisation="Harbour QA Movers", organisation_type="logistics",
                                        email="ops@harbourqa.example") | {"lead_id": "QA-PASS-1"}, "cid-1")  # fmt: skip
    p = prospect(session, "Harbour QA Movers")
    assert p.external_ref == "QA-PASS-1" and p.sector == "Logistics" and len(p.emails) == 1


async def test_QA1_duplicate_lead_from_another_source_record_is_not_processed(runner: Runner, session: Session) -> None:
    await runner.receive(intake.ProspectIn(**FIVE[0]), origin_of(1))
    await runner.receive(intake.ProspectIn(**(FIVE[0] | {"prospect_id": "QA-1-again"})), origin_of(2))
    session.expire_all()
    rows = session.scalars(select(m.Prospect).where(m.Prospect.company_name == "Lotus Logistics")).all()
    assert sorted(r.intake_status for r in rows) == ["duplicate", "valid"]
    assert sum(len(r.emails) for r in rows) == 1  # the duplicate gets no email


# ---- QA2: automatic email generation and sending ---------------------------------------------------------


def test_QA11_smtp_failures(engine: Engine, session: Session) -> None:
    from app.adapters.mailer import make_mailer, make_smtp
    from conftest import drafted
    from dataclasses import replace

    # 6. Credentials missing: real sending stays off, and the SMTP mailer refuses to start.
    no_creds = replace(real(), smtp_host="")
    assert not no_creds.sends_for_real and make_mailer(no_creds).name != "smtp"
    with pytest.raises(ValueError):
        make_smtp(no_creds)
    cases = [(NotSent("SMTP: could not connect (ConnectionRefusedError)"), "failed"),  # 7. connection failure
             (Uncertain("SMTP: connection failed while sending (TimeoutError)"), "uncertain"),  # 8. timeout
             (Rejected("SMTP: recipient refused [550]"), "failed")]  # 9. sending failure  # fmt: skip
    for i, (error, status) in enumerate(cases):
        e = drafted(session, prospect_id=f"QA-S{i}", company_name=f"Smtp QA {i}", email=f"s{i}@{MOCK_DOMAIN}")
        emails.approve(session, e.id, "qa", real())
        session.commit()
        mailer = FailingMailer(error)
        assert sending.send_one(engine, real(), mailer, e.id) == 0
        assert sending.send_one(engine, real(), mailer, e.id) == 0 and mailer.calls == 1  # never retried blindly
        session.expire_all()
        e = session.get_one(m.Email, e.id)
        assert e.status == status and e.sent_at is None and e.error


def test_QA11_two_threads_send_the_same_email_once(tmp_path) -> None:
    """15b. The sending layer on its own: two threads at once, on a file database that threads really share."""
    from concurrent.futures import ThreadPoolExecutor

    from app.db import Base
    from conftest import drafted
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}", connect_args={"timeout": 30})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        e = drafted(session, prospect_id="QA-RACE", company_name="Race QA Co", email=f"race@{MOCK_DOMAIN}")
        emails.approve(session, e.id, "qa", real())
        session.commit()
        email_id = e.id
    mailer = RecordingMailer()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: sending.send_one(engine, real(), mailer, email_id), range(4)))
    assert sorted(results) == [0, 0, 0, 1] and len(mailer.sent) == 1
    engine.dispose()


# ---- QA12: security and permissions -------------------------------------------------------------------------

