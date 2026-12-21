"""Email lifecycle up to the send: draft, edit, approve or reject, and verified events after the send."""

from collections.abc import Sequence

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.models import EventType
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models as m
from app.config import Settings
from app.models import EmailStatus as E
from app.services import drafting
from app.services.common import (
    Conflict,
    NotEligible,
    NotFound,
    contact_blockers,
    emit,
    get_email,
    log,
    reserved_domain,
)

EDITABLE = (E.DRAFT, E.PENDING_APPROVAL, E.APPROVED)


def add_draft(
    session: Session,
    prospect: m.Prospect,
    written: drafting.Written,
    *,
    kind: str = m.EmailKind.INITIAL,
    attempt: int = 1,
    actor: str = "outreach_agent",
) -> m.Email:
    """Stores a written email waiting for approval. Raises Conflict if this email already exists."""
    blockers = contact_blockers(session, prospect, for_reengagement=kind == m.EmailKind.REENGAGEMENT)
    if blockers:
        raise NotEligible("Not eligible for an email: " + "; ".join(blockers))
    if kind == m.EmailKind.INITIAL and any(e.kind == m.EmailKind.INITIAL for e in prospect.emails):
        raise Conflict("This prospect already has its one initial email")
    email = m.Email(
        prospect_id=prospect.id,
        kind=kind,
        attempt=attempt,
        generated_subject=written.email.subject,
        generated_body=written.email.body,
        generated_by=written.by,
        subject=written.email.subject,
        body=written.email.body,
        status=E.PENDING_APPROVAL,
    )
    session.add(email)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise Conflict(f"This prospect already has a {kind} email number {attempt}") from None
    prospect.emails.append(email)
    log(
        session,
        prospect,
        actor,
        "email.drafted",
        email_id=email.id,
        kind=kind,
        attempt=attempt,
        by=written.by,
    )
    emit(session, EventType.SEQUENCE_DRAFT_READY, prospect_id=prospect.id, email_id=email.id, kind=kind)
    return email


def edit(session: Session, email_id: int, subject: str | None, body: str | None, actor: str) -> m.Email:
    email = get_email(session, email_id, lock=True)
    if email.status not in EDITABLE:
        raise Conflict(f"This email is {email.status} and can no longer be edited")
    new_subject = email.subject if subject is None else subject.strip()
    new_body = email.body if body is None else body.strip()
    if problems := drafting.check_text(new_subject, new_body):
        raise drafting.InvalidDraft("; ".join(problems))
    changed = (new_subject, new_body) != (email.subject, email.body)
    email.subject, email.body = new_subject, new_body
    email.edited = email.edited or changed
    if changed and email.status == E.APPROVED:
        # An approval covers the text that was approved, not a later edit.
        email.status, email.approved_at, email.approved_by = E.PENDING_APPROVAL, None, None
    log(session, email.prospect, actor, "email.edited", email_id=email.id, changed=changed)
    return email


def approve(session: Session, email_id: int, actor: str, settings: Settings) -> m.Email:
    email = get_email(session, email_id, lock=True)
    if email.status not in (E.DRAFT, E.PENDING_APPROVAL):
        raise Conflict(f"This email is {email.status}, not waiting for approval")
    prospect = email.prospect
    blockers = contact_blockers(session, prospect, for_reengagement=email.kind == m.EmailKind.REENGAGEMENT)
    if blockers:
        raise NotEligible("Cannot approve: " + "; ".join(blockers))
    if problems := drafting.check_text(email.subject, email.body):
        raise drafting.InvalidDraft("; ".join(problems))
    if settings.sends_for_real and reserved_domain(prospect.email):
        raise Conflict("This address is on a reserved test domain; it can never be sent through real SMTP")
    email.status, email.approved_by, email.approved_at = E.APPROVED, actor, utcnow()
    log(session, prospect, actor, "email.approved", email_id=email.id, mode=settings.sending_mode)
    emit(session, EventType.APPROVAL_DECIDED, kind="email", email_id=email.id, prospect_id=prospect.id,
         decision="approved")  # fmt: skip
    return email


def approve_many(
    session: Session, email_ids: Sequence[int], actor: str, settings: Settings
) -> dict[str, list]:
    """Batch approval of emails a person has previewed. Each one is checked on its own."""
    approved, refused = [], []
    for email_id in dict.fromkeys(email_ids):
        try:
            approve(session, email_id, actor, settings)
            session.commit()
            approved.append(email_id)
        except (Conflict, NotEligible, NotFound, drafting.InvalidDraft) as exc:
            session.rollback()
            refused.append({"email_id": email_id, "reason": str(exc)})
        except Exception as exc:  # noqa: BLE001 - one bad row must not stop the batch
            session.rollback()
            refused.append({"email_id": email_id, "reason": type(exc).__name__})
    return {"approved": approved, "refused": refused}


def reject(session: Session, email_id: int, actor: str, reason: str | None) -> m.Email:
    email = get_email(session, email_id, lock=True)
    if email.status not in EDITABLE:
        raise Conflict(f"This email is {email.status} and cannot be rejected")
    email.status = E.REJECTED
    log(session, email.prospect, actor, "email.rejected", email_id=email.id, reason=reason)
    emit(session, EventType.APPROVAL_DECIDED, kind="email", email_id=email.id, prospect_id=email.prospect_id,
         decision="rejected")  # fmt: skip
    return email


def cancel_open(session: Session, prospect: m.Prospect, actor: str, why: str) -> int:
    """Stops every email that has not gone out yet. Used on reply, decline and unsubscribe."""
    count = 0
    for email in prospect.emails:
        if email.status in EDITABLE:
            email.status, email.error = E.CANCELLED, why
            count += 1
    if count:
        log(session, prospect, actor, "email.cancelled", count=count, reason=why)
    return count


VERIFIED_EVENTS = {"delivery_confirmed": E.DELIVERY_CONFIRMED, "bounced": E.BOUNCED}
VERIFIED_SOURCES = ("dsn", "provider_report", "mailbox_check")
# Engagement events come only from a tracking integration and never change the delivery status.
ENGAGEMENT_EVENTS = ("opened", "clicked")


def record_event(
    session: Session, email_id: int, event_type: str, source: str, evidence: str, actor: str
) -> m.Email:
    """Records a delivery confirmation or bounce from a verifiable source (a DSN, a provider report).

    SMTP acceptance is not delivery, and a simulated email was never delivered anywhere.
    """
    if event_type in ENGAGEMENT_EVENTS:
        if source != "tracking_integration":
            raise Conflict("Opens and clicks can only come from a connected tracking integration")
        email = get_email(session, email_id, lock=True)
        if email.status not in (E.SMTP_ACCEPTED, E.DELIVERY_CONFIRMED, E.REPLIED):
            raise Conflict(f"This email is {email.status}; it was not sent out, so it cannot be {event_type}")
        email.events.append(m.EmailEvent(type=event_type, source=source, detail=evidence))
        log(session, email.prospect, actor, f"email.{event_type}", email_id=email.id, source=source)
        return email
    if source == "tracking_integration":
        raise Conflict("A tracking integration reports opens and clicks only")
    if event_type not in VERIFIED_EVENTS:
        raise Conflict("Only delivery_confirmed, bounced, opened and clicked can be recorded")
    if source not in VERIFIED_SOURCES:
        raise Conflict(f"source must be one of: {', '.join(VERIFIED_SOURCES)}")
    email = get_email(session, email_id, lock=True)
    if email.status == E.SIMULATED:
        raise Conflict("This email was only simulated; it was never delivered or bounced")
    allowed_from = (E.SMTP_ACCEPTED, E.DELIVERY_CONFIRMED) if event_type == "bounced" else (E.SMTP_ACCEPTED,)
    if email.status not in allowed_from:
        raise Conflict(f"This email is {email.status}; a {event_type} event does not apply")
    email.status = VERIFIED_EVENTS[event_type]
    email.events.append(m.EmailEvent(type=event_type, source=source, detail=evidence))
    log(session, email.prospect, actor, f"email.{event_type}", email_id=email.id, source=source)
    return email


def initial_email(prospect: m.Prospect) -> m.Email | None:
    return next((e for e in prospect.emails if e.kind == m.EmailKind.INITIAL), None)


def open_email(session: Session, prospect_id: int) -> m.Email | None:
    query = select(m.Email).where(m.Email.prospect_id == prospect_id, m.Email.status.in_(EDITABLE)).limit(1)
    return session.scalar(query)
