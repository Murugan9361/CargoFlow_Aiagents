"""Time-driven work, run once per scheduler tick. Every function is idempotent: running it twice changes nothing.

- No response: a sent email with no reply for OUTREACH_NO_RESPONSE_DAYS moves the prospect to no_response.
- Re-engagement: off until an administrator turns it on. Every 15 or 30 days, at most N (default 3) attempts,
  only for eligible no_response prospects. It only writes a draft; a person approves each one.
- Follow up later: on the date the prospect asked for, a reminder is logged and, if follow-ups are enabled,
  a draft is written for approval.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.config import Settings
from app.models import ResponseStatus as R
from app.services.common import contact_blockers, log, runtime_settings


@dataclass(frozen=True)
class DraftJob:
    prospect_id: int
    kind: str
    attempt: int


def _latest_sent(prospect: m.Prospect) -> datetime | None:
    times = [e.sent_at for e in prospect.emails if e.sent_at and e.status in m.SENT_EMAIL]
    return max(times) if times else None


def _has_open_email(prospect: m.Prospect) -> bool:
    return any(e.status in m.OPEN_EMAIL or e.status == m.EmailStatus.SENDING for e in prospect.emails)


def mark_no_response(session: Session, env: Settings, now: datetime) -> int:
    cutoff = now - timedelta(days=env.no_response_days)
    moved = 0
    for prospect in session.scalars(select(m.Prospect).where(m.Prospect.response_status == R.AWAITING)):
        sent = _latest_sent(prospect)
        if sent is not None and sent <= cutoff and not prospect.responses:
            prospect.response_status = R.NO_RESPONSE
            log(session, prospect, "outreach_agent", "prospect.no_response", days=env.no_response_days)
            moved += 1
    return moved


def plan_reengagement(session: Session, env: Settings, now: datetime) -> list[DraftJob]:
    """Sets next_reengage_at for every no_response prospect and returns the drafts that are due now."""
    cfg = runtime_settings(session, env)
    jobs: list[DraftJob] = []
    for prospect in session.scalars(select(m.Prospect).where(m.Prospect.response_status == R.NO_RESPONSE)):
        blockers = contact_blockers(session, prospect, for_reengagement=True)
        done = prospect.reengage_attempts >= cfg.reengagement_max_attempts
        if not cfg.reengagement_enabled or blockers or done or _has_open_email(prospect):
            if prospect.next_reengage_at is not None and (not cfg.reengagement_enabled or blockers or done):
                prospect.next_reengage_at = None
                log(
                    session,
                    prospect,
                    "outreach_agent",
                    "reengagement.unscheduled",
                    reason=(
                        "disabled"
                        if not cfg.reengagement_enabled
                        else ("; ".join(blockers) or "attempt limit")
                    ),
                )
            continue
        # Counted from the last send or the last rejected draft, whichever is later.
        rejected = [
            e.updated_at
            for e in prospect.emails
            if e.kind == m.EmailKind.REENGAGEMENT and e.status == m.EmailStatus.REJECTED
        ]
        base = max([t for t in [_latest_sent(prospect), *rejected] if t is not None], default=None)
        if base is None:
            continue
        due = base + timedelta(days=cfg.reengagement_interval_days)
        if prospect.next_reengage_at != due:
            prospect.next_reengage_at = due
            log(
                session,
                prospect,
                "outreach_agent",
                "reengagement.scheduled",
                at=due.isoformat(),
                attempt=prospect.reengage_attempts + 1,
                interval_days=cfg.reengagement_interval_days,
            )
        if due <= now:
            attempt = sum(1 for e in prospect.emails if e.kind == m.EmailKind.REENGAGEMENT) + 1
            jobs.append(DraftJob(prospect.id, m.EmailKind.REENGAGEMENT, attempt))
    return jobs


def plan_follow_ups(session: Session, env: Settings, now: datetime) -> list[DraftJob]:
    cfg = runtime_settings(session, env)
    jobs: list[DraftJob] = []
    query = select(m.Prospect).where(
        m.Prospect.response_status == R.FOLLOW_UP_LATER,
        m.Prospect.follow_up_at.is_not(None),
        m.Prospect.follow_up_at <= now,
    )
    for prospect in session.scalars(query):
        assert prospect.follow_up_at is not None
        stamp = prospect.follow_up_at.isoformat()
        reminders = session.scalars(
            select(m.Activity.detail).where(
                m.Activity.prospect_id == prospect.id, m.Activity.action == "follow_up.due"
            )
        )
        if not any((d or {}).get("requested_for") == stamp for d in reminders):
            log(session, prospect, "outreach_agent", "follow_up.due", requested_for=stamp,
                drafting=cfg.followup_enabled)  # fmt: skip
        # One follow-up draft per request: a request is the latest response that asked for it.
        asked_at = prospect.responses[-1].received_at if prospect.responses else prospect.follow_up_at
        already = any(e.kind == m.EmailKind.FOLLOW_UP and e.created_at >= asked_at for e in prospect.emails)
        if (
            cfg.followup_enabled
            and not already
            and not _has_open_email(prospect)
            and not contact_blockers(session, prospect)
        ):
            attempt = sum(1 for e in prospect.emails if e.kind == m.EmailKind.FOLLOW_UP) + 1
            jobs.append(DraftJob(prospect.id, m.EmailKind.FOLLOW_UP, attempt))
    return jobs
