"""No response, re-engagement (15 / 30 days, attempt limit, off by default) and follow-up reminders."""

from datetime import timedelta

from app import models as m
from app.services import emails, responses, scheduling, sending
from app.services.common import runtime_settings
from app.services.runner import Runner
from cargoflow_shared.db import utcnow
from conftest import SETTINGS, RecordingMailer, real, sent
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session


def enable(session: Session, **kw: object) -> None:
    """Re-engagement is off in the MVP and has no switch on the page; the tests turn it on directly."""
    cfg = runtime_settings(session, SETTINGS)
    for key, value in {"reengagement_enabled": True, **kw}.items():
        setattr(cfg, key, value)
    session.commit()


def test_no_response_after_the_waiting_window(engine: Engine, session: Session) -> None:
    fresh = sent(engine, session, days_ago=2, email_permission=True)
    old = sent(
        engine,
        session,
        days_ago=8,
        prospect_id="T-2",
        email="b@b.example",
        company_name="B",
        email_permission=True,
    )
    assert scheduling.mark_no_response(session, SETTINGS, utcnow()) == 1
    assert (fresh.response_status, old.response_status) == ("awaiting_reply", "no_response")


async def test_reengagement_is_off_by_default(engine: Engine, session: Session, runner: Runner) -> None:
    sent(engine, session, days_ago=40, email_permission=True)
    assert runtime_settings(session, SETTINGS).reengagement_enabled is False
    done = await runner.tick()
    session.expire_all()
    prospect = session.scalar(select(m.Prospect))
    assert prospect is not None and prospect.response_status == "no_response"
    assert done["drafted_scheduled"] == 0 and prospect.next_reengage_at is None and len(prospect.emails) == 1


async def test_reengagement_waits_for_the_interval_then_drafts_once(
    engine: Engine, session: Session, runner: Runner
) -> None:
    prospect = sent(engine, session, days_ago=20, email_permission=True)
    enable(session, reengagement_interval_days=30)
    await runner.tick()
    session.expire_all()
    prospect = session.get_one(m.Prospect, prospect.id)
    first_sent = prospect.emails[0].sent_at
    assert prospect.next_reengage_at == first_sent + timedelta(days=30)
    assert len(prospect.emails) == 1  # not due yet

    await runner.tick(utcnow() + timedelta(days=11))
    await runner.tick(utcnow() + timedelta(days=11))  # a second tick must not draft again
    session.expire_all()
    drafts = [e for e in session.get_one(m.Prospect, prospect.id).emails if e.kind == "reengagement"]
    assert [(e.attempt, e.status) for e in drafts] == [(1, "pending_approval")]


def test_15_day_interval(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, days_ago=10, email_permission=True)
    prospect.response_status = "no_response"
    session.commit()
    enable(session, reengagement_interval_days=15)
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow()) == []
    assert prospect.next_reengage_at == prospect.emails[0].sent_at + timedelta(days=15)
    jobs = scheduling.plan_reengagement(session, SETTINGS, utcnow() + timedelta(days=6))
    assert [(j.kind, j.attempt) for j in jobs] == [("reengagement", 1)]


def test_attempt_limit_stops_reengagement(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, days_ago=200, email_permission=True)
    prospect.response_status = "no_response"
    session.commit()
    enable(session, reengagement_interval_days=15, reengagement_max_attempts=3)
    now = utcnow()
    for attempt in (1, 2, 3):
        jobs = scheduling.plan_reengagement(session, SETTINGS, now)
        assert [j.attempt for j in jobs] == [attempt]
        from app.services import drafting

        email = emails.add_draft(session, prospect, drafting.Written(drafting.DraftEmail(subject="s", body="b"), "t"),
                                 kind="reengagement", attempt=attempt)  # fmt: skip
        emails.approve(session, email.id, "t", real())
        session.commit()
        sending.send_one(engine, real(), RecordingMailer(), email.id, now - timedelta(days=16))
        session.expire_all()
        prospect = session.get_one(m.Prospect, prospect.id)
    assert prospect.reengage_attempts == 3
    assert scheduling.plan_reengagement(session, SETTINGS, now + timedelta(days=60)) == []
    assert prospect.next_reengage_at is None


def test_reengagement_needs_contact_eligibility(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, days_ago=60)  # email_permission not stated by the source
    prospect.response_status = "no_response"
    session.commit()
    enable(session, reengagement_interval_days=15)
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow()) == []


def test_reengagement_skips_declined_and_unsubscribed(engine: Engine, session: Session) -> None:
    declined = sent(engine, session, days_ago=60, email_permission=True)
    responses.record(session, declined.id, "Not interested", source="manual", actor="t")
    gone = sent(
        engine,
        session,
        days_ago=60,
        prospect_id="T-2",
        email="b@b.example",
        company_name="B",
        email_permission=True,
    )
    gone.response_status = "no_response"
    responses.unsubscribe(session, gone, source="manual", actor="t")
    session.commit()
    enable(session, reengagement_interval_days=15)
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow()) == []


def test_reply_stops_reengagement(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, days_ago=60, email_permission=True)
    prospect.response_status = "no_response"
    session.commit()
    enable(session, reengagement_interval_days=15)
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow())
    responses.record(session, prospect.id, "Interested, call me", source="manual", actor="t")
    session.commit()
    assert prospect.next_reengage_at is None
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow()) == []


async def test_follow_up_reminder_on_the_requested_date(
    engine: Engine, session: Session, runner: Runner
) -> None:
    prospect = sent(engine, session, days_ago=1, email_permission=True)
    responses.record(session, prospect.id, "Please get back to me in 2 weeks", source="manual", actor="t")
    session.commit()
    await runner.tick()
    assert _actions(session, prospect.id).count("follow_up.due") == 0

    await runner.tick(utcnow() + timedelta(days=15))
    await runner.tick(utcnow() + timedelta(days=15))
    assert _actions(session, prospect.id).count("follow_up.due") == 1
    session.expire_all()
    assert len(session.get_one(m.Prospect, prospect.id).emails) == 1  # follow-up drafting is off by default

    runtime_settings(session, SETTINGS).followup_enabled = True
    session.commit()
    await runner.tick(utcnow() + timedelta(days=15))
    session.expire_all()
    kinds = [(e.kind, e.status) for e in session.get_one(m.Prospect, prospect.id).emails]
    assert ("follow_up", "pending_approval") in kinds


def _actions(session: Session, prospect_id: int) -> list[str]:
    session.expire_all()
    return list(session.scalars(select(m.Activity.action).where(m.Activity.prospect_id == prospect_id)))
