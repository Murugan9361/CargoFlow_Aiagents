"""Sends approved emails. One call to send_due() is one scheduler tick.

An email is claimed with a conditional UPDATE (approved -> sending) before anything goes out, so two
workers, two clicks or a retry can never send it twice. A send cut off mid-way becomes `uncertain`
and is never resent without a person deciding.
"""

import base64
import hashlib
import hmac
import logging
import random
from datetime import UTC, datetime, time, timedelta, timezone
from email.utils import formataddr, parseaddr

from cargoflow_shared.db import utcnow
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from app import models as m
from app.adapters import EmailProvider, NotSent, OutgoingEmail, Rejected, Uncertain
from app.config import Settings
from app.models import EmailStatus as E
from app.models import ResponseStatus as R
from app.services.common import Conflict, contact_blockers, get_email, log, reserved_domain, runtime_settings

log_ = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30), "IST")
FOOTER = (
    '\n\n--\nIf you would rather not hear from us, reply with "unsubscribe" and we will not email you again.'
)


# The CRM drafts end with their own opt-out line ("reply 'stop'"), so they get no second footer.
OWN_OPT_OUT = "just reply 'stop'"


def click_token(settings: Settings, email_id: int) -> str:
    """A signed token for the tracked product link of one email. Verified by click_email_id()."""
    mac = hmac.new(settings.tracking_secret.encode(), f"click:{email_id}".encode(), hashlib.sha256).digest()[:12]
    return f"{email_id}.{base64.urlsafe_b64encode(mac).decode().rstrip('=')}"


def click_email_id(settings: Settings, token: str) -> int | None:
    head, _, _ = token.partition(".")
    if not settings.tracking_secret or not head.isdigit():
        return None
    return int(head) if hmac.compare_digest(click_token(settings, int(head)), token) else None


def with_tracking(settings: Settings, email: m.Email, text: str) -> str:
    """Adds the tracked product link just above the closing lines, when tracking is configured."""
    if not settings.tracking_enabled or email.id is None:
        return text
    link = f"Product overview: {settings.tracking_base_url}/track/c/{click_token(settings, email.id)}"
    marker = "Share your phone number for any queries"
    head, found, tail = text.partition(marker)
    return f"{head}{link}\n\n{found}{tail}" if found else f"{text}\n\n{link}"


def build_email(settings: Settings, prospect: m.Prospect, email: m.Email) -> OutgoingEmail:
    sender = formataddr(("CargoFlow", settings.smtp_from_email))
    reply_address = parseaddr(settings.reply_to or settings.smtp_from_email)[1]
    headers = {"List-Unsubscribe": f"<mailto:{reply_address}?subject=unsubscribe>"} if reply_address else {}
    text = email.body if OWN_OPT_OUT in email.body else email.body + FOOTER
    return OutgoingEmail(
        to=prospect.email or "",
        subject=email.subject,
        text=with_tracking(settings, email, text),
        sender=sender,
        reply_to=settings.reply_to,
        key=email.send_key,
        headers=headers,
    )


def used_today(session: Session, now: datetime) -> int:
    today = now.replace(tzinfo=UTC).astimezone(IST).date()
    start = datetime.combine(today, time.min, IST).astimezone(UTC).replace(tzinfo=None)
    query = (
        select(func.count())
        .select_from(m.Email)
        .where(m.Email.attempted_at >= start, m.Email.status.notin_([E.FAILED, E.APPROVED, E.CANCELLED]))
    )
    return session.scalar(query) or 0


def send_due(engine: Engine, settings: Settings, mailer: EmailProvider, now: datetime | None = None) -> int:
    now = now or utcnow()
    with Session(engine) as session:
        room = settings.daily_limit - used_today(session, now)
        if room <= 0:
            return 0
        ids = list(
            session.scalars(
                select(m.Email.id)
                .where(m.Email.status == E.APPROVED)
                .order_by(m.Email.approved_at)
                .limit(room)
            )
        )
    return sum(send_one(engine, settings, mailer, email_id, now) for email_id in ids)


def queue_state(session: Session, settings: Settings, now: datetime) -> tuple[bool, str]:
    """(may send now, why not). The paced queue sends one email, then waits a random 30-120 s gap."""
    cfg = runtime_settings(session, settings)
    if cfg.sending_paused:
        return False, "paused"
    if settings.daily_limit - used_today(session, now) <= 0:
        return False, "daily limit reached"
    if cfg.next_send_at is not None and cfg.next_send_at > now:
        return False, "waiting for the gap between sends"
    return True, ""


def send_next(
    engine: Engine,
    settings: Settings,
    mailer: EmailProvider,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> int:
    """One step of the paced queue: sends the oldest approved email if pause, limit and gap allow."""
    now = now or utcnow()
    with Session(engine) as session:
        ok, _ = queue_state(session, settings, now)
        if not ok:
            return 0
        email_id = session.scalar(
            select(m.Email.id).where(m.Email.status == E.APPROVED).order_by(m.Email.approved_at, m.Email.id).limit(1)
        )
        if email_id is None:
            return 0
    sent = send_one(engine, settings, mailer, email_id, now)
    gap = (rng or random).randint(settings.send_gap_min_seconds, settings.send_gap_max_seconds)
    with Session(engine) as session:
        runtime_settings(session, settings).next_send_at = now + timedelta(seconds=gap)
        session.commit()
    return sent


def set_paused(session: Session, settings: Settings, paused: bool, actor: str) -> m.OutreachSettings:
    cfg = runtime_settings(session, settings)
    cfg.sending_paused, cfg.updated_by = paused, actor
    log(session, None, actor, "sending.paused" if paused else "sending.resumed")
    return cfg


def send_one(
    engine: Engine, settings: Settings, mailer: EmailProvider, email_id: int, now: datetime | None = None
) -> int:
    """Sends one approved email. Returns 1 if it went out (or was simulated), else 0."""
    now = now or utcnow()
    mode = "smtp" if settings.sends_for_real else "simulation"
    with Session(engine) as session:
        claimed = session.execute(
            update(m.Email)
            .where(m.Email.id == email_id, m.Email.status == E.APPROVED)
            .values(status=E.SENDING, attempted_at=now, error=None, mode=mode)
        ).rowcount
        session.commit()
        if not claimed:
            return 0
        email = session.get_one(m.Email, email_id)
        prospect = email.prospect
        if email.smtp_message_id or email.sent_at:
            # Already went out once (a message id is recorded): never send it again.
            email.status = E.SMTP_ACCEPTED if email.mode == "smtp" else E.SIMULATED
            log(session, prospect, "outreach_agent", "email.duplicate_blocked", email_id=email.id,
                message_id=email.smtp_message_id)  # fmt: skip
            session.commit()
            return 0
        # Checked again at the last moment: a reply or an unsubscribe may have arrived since approval.
        blockers = contact_blockers(
            session, prospect, for_reengagement=email.kind == m.EmailKind.REENGAGEMENT
        )
        if mode == "smtp" and reserved_domain(prospect.email):
            blockers.append("reserved test-domain address")
        if blockers:
            email.status, email.error = E.CANCELLED, "; ".join(blockers)
            log(
                session, prospect, "outreach_agent", "email.send_blocked", email_id=email.id, reasons=blockers
            )
            session.commit()
            return 0
        outgoing = build_email(settings, prospect, email)
        session.commit()  # no transaction stays open while we wait on the network

        outcome, error, delivery = E.SMTP_ACCEPTED, None, None
        try:
            delivery = mailer.send(outgoing)
        except (NotSent, Rejected) as exc:
            outcome, error = E.FAILED, str(exc)
        except Uncertain as exc:
            outcome, error = E.UNCERTAIN, str(exc)
        except Exception as exc:  # noqa: BLE001
            log_.exception("unexpected error while sending", extra={"email_id": email_id})
            outcome, error = E.UNCERTAIN, f"unexpected error: {type(exc).__name__}"
        if outcome == E.SMTP_ACCEPTED and mode == "simulation":
            outcome = E.SIMULATED

        session.refresh(email, with_for_update=True)
        email.status, email.error = outcome, error
        event_type = {E.SIMULATED: "simulated", E.SMTP_ACCEPTED: "smtp_accepted"}.get(outcome, str(outcome))
        email.events.append(
            m.EmailEvent(
                type=event_type,
                source=mode,
                detail=error or (delivery and delivery.response),
                occurred_at=now,
            )
        )
        if delivery is not None:
            email.sent_at, email.smtp_message_id = now, delivery.message_id
            email.smtp_response = (delivery.response or "")[:255]
            if prospect.response_status == R.NONE:
                prospect.response_status = R.AWAITING
            if email.kind == m.EmailKind.REENGAGEMENT:
                prospect.reengage_attempts += 1
                prospect.next_reengage_at = None  # set again when the waiting window passes
        log(session, prospect, "outreach_agent", f"email.{event_type}", email_id=email.id, mode=mode,
            kind=email.kind, error=error)  # fmt: skip
        session.commit()
        return 1 if delivery is not None else 0


def recover_interrupted(engine: Engine) -> int:
    """An email still `sending` at startup was cut off mid-send, so nobody knows if it went out."""
    with Session(engine) as session:
        rows = list(session.scalars(select(m.Email).where(m.Email.status == E.SENDING)))
        for email in rows:
            email.status, email.error = E.UNCERTAIN, "The service restarted while this email was being sent."
            log(
                session,
                email.prospect,
                "outreach_agent",
                "email.uncertain",
                email_id=email.id,
                reason="restart",
            )
        session.commit()
        return len(rows)


def resolve(session: Session, email_id: int, action: str, actor: str) -> m.Email:
    """A person decides about a failed or uncertain email: retry it, or record that it did go out."""
    email = get_email(session, email_id, lock=True)
    if email.status not in (E.FAILED, E.UNCERTAIN):
        raise Conflict(f"This email is {email.status}; only a failed or uncertain email can be resolved")
    if action == "retry":
        email.status, email.error = E.APPROVED, None
    elif action == "mark_sent":
        if email.status != E.UNCERTAIN:
            raise Conflict("Only an uncertain email can be marked as sent")
        email.status, email.sent_at = (
            E.SMTP_ACCEPTED if email.mode == "smtp" else E.SIMULATED
        ), email.attempted_at
        email.events.append(m.EmailEvent(type="marked_sent", source="manual", detail=f"confirmed by {actor}"))
    else:
        email.status = E.CANCELLED
    log(session, email.prospect, actor, f"email.resolve.{action}", email_id=email.id)
    return email
