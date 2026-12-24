"""Small pieces every outreach service module uses: errors, normalisation, history, unsubscribe checks."""

import hashlib
import re
from datetime import datetime
from typing import Any

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.models import EventType
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.config import Settings


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class NotEligible(Exception):
    pass


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
# RFC 2606 / 6761 names: reserved for testing, never real mailboxes.
RESERVED_DOMAIN = re.compile(
    r"(?:^|\.)(?:example\.(?:com|net|org)|example|test|invalid|localhost)$", re.IGNORECASE
)


def normalize_email(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    return v or None


def valid_email(value: str | None) -> bool:
    return bool(value) and len(value or "") <= 254 and EMAIL_RE.match(value or "") is not None


def reserved_domain(email: str | None) -> bool:
    return bool(email) and RESERVED_DOMAIN.search((email or "").rpartition("@")[2]) is not None


def normalize_phone(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    return digits if 10 <= len(digits) <= 15 else None


def email_hash(email: str | None) -> str | None:
    e = normalize_email(email)
    return hashlib.sha256(f"email:{e}".encode()).hexdigest() if e else None


def is_unsubscribed(session: Session, email: str | None) -> bool:
    h = email_hash(email)
    if h is None:
        return False
    query = (
        select(m.Unsubscribe.id).where(m.Unsubscribe.hash == h, m.Unsubscribe.revoked_at.is_(None)).limit(1)
    )
    return session.scalar(query) is not None


def log(session: Session, prospect: m.Prospect | None, actor: str, action: str, **detail: Any) -> None:
    """Adds one history line. Detail must never hold a secret."""
    session.add(
        m.Activity(prospect_id=prospect.id if prospect else None, actor=actor, action=action, detail=detail)
    )
    if prospect is not None:
        prospect.last_activity_at = utcnow()


def emit(session: Session, event_type: EventType, **payload: Any) -> None:
    """Payloads carry ids only: event streams outlive a delete-my-data request."""
    session.add(m.OutboxEvent(type=str(event_type), payload=payload))


def runtime_settings(session: Session, env: Settings) -> m.OutreachSettings:
    row = session.get(m.OutreachSettings, 1)
    if row is None:
        row = m.OutreachSettings(
            id=1,
            reengagement_enabled=env.reengagement_enabled,
            reengagement_interval_days=env.reengagement_interval_days,
            reengagement_max_attempts=env.reengagement_max_attempts,
            followup_enabled=env.followup_enabled,
        )
        session.add(row)
        session.flush()
    return row


def get_prospect(session: Session, prospect_id: int, lock: bool = False) -> m.Prospect:
    prospect = session.get(m.Prospect, prospect_id, with_for_update=lock)
    if prospect is None:
        raise NotFound("Prospect not found")
    return prospect


def get_email(session: Session, email_id: int, lock: bool = False) -> m.Email:
    email = session.get(m.Email, email_id, with_for_update=lock)
    if email is None:
        raise NotFound("Email not found")
    return email


def approval_blockers(prospect: m.Prospect) -> list[str]:
    """Why nothing may be drafted, scheduled, routed or sent for this lead yet. A submission from the Research Agent
    is not an approval: a person approves it in the Outreach Agent first."""
    if prospect.approval_status == m.ApprovalStatus.PENDING:
        return ["awaiting approval in the Outreach Agent"]
    if prospect.approval_status == m.ApprovalStatus.REJECTED:
        return ["was rejected in the Outreach Agent"]
    return []


def contact_blockers(session: Session, prospect: m.Prospect, *, for_reengagement: bool = False) -> list[str]:
    """Every reason this prospect must not be emailed now. Empty list = eligible."""
    reasons = approval_blockers(prospect)
    if prospect.intake_status != m.IntakeStatus.VALID:
        reasons.append(f"intake status is {prospect.intake_status}")
    if not valid_email(prospect.email):
        reasons.append("no valid email address")
    if prospect.email_permission is False:
        reasons.append("the source says this contact must not be emailed")
    if prospect.response_status == m.ResponseStatus.UNSUBSCRIBED or is_unsubscribed(session, prospect.email):
        reasons.append("unsubscribed")
    if prospect.response_status == m.ResponseStatus.NOT_INTERESTED:
        reasons.append("declined (not interested)")
    if any(e.status == m.EmailStatus.BOUNCED for e in prospect.emails):
        reasons.append("an earlier email to this address bounced")
    if for_reengagement:
        if prospect.response_status != m.ResponseStatus.NO_RESPONSE:
            reasons.append(f"response status is {prospect.response_status}, not no_response")
        if prospect.email_permission is None and not prospect.consent_note:
            reasons.append("no contact-eligibility information recorded for a repeat email")
    return reasons


def as_naive(value: datetime | None) -> datetime | None:
    """API datetimes may carry a zone; the database stores naive UTC."""
    if value is None or value.tzinfo is None:
        return value
    from datetime import UTC

    return value.astimezone(UTC).replace(tzinfo=None)
