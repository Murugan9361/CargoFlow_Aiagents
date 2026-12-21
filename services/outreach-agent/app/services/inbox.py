"""Mailbox events: bounces, auto-replies and real replies, matched to the outreach email they answer.

Order of decisions:
1. Rules catch bounces (delivery status reports) and auto-replies (headers, subjects). An auto-reply is not a
   reply: it changes nothing about the lead.
2. A reply that only says "stop" (or asks to unsubscribe) is caught by rules too, so an opt-out never
   depends on a model.
3. Claude classifies every other reply: ok, not_ok, not_interested or stop. Without an LLM key the rule
   classifier decides.

A hard bounce suppresses the address and stops the sequence. A soft bounce is recorded only.
"""

import email
import email.policy
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any, Literal

from cargoflow_shared.db import utcnow
from cargoflow_shared.llm import LLMError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.models import EmailStatus as E
from app.models import ResponseStatus as R
from app.services import drafting, responses
from app.services.common import Conflict, email_hash, log, normalize_email, normalize_phone

log_ = logging.getLogger(__name__)

_MSGID = re.compile(r"<[^<>\s]+@[^<>\s]+>")
_STATUS = re.compile(r"\b([245])\.(\d{1,3})\.(\d{1,3})\b")
_BOUNCE_SUBJECT = re.compile(
    r"undeliver|delivery status notification|mail delivery (?:failed|failure|subsystem)|returned mail"
    r"|failure notice|delivery has failed|could not be delivered",
    re.IGNORECASE,
)
_AUTO_SUBJECT = re.compile(
    r"^\s*(?:automatic reply|auto(?:matic)?[- ]?reply|auto:|out of (?:the )?office|away from|on leave|ooo\b)",
    re.IGNORECASE,
)
_PHONE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b")
_REASONS = {
    "5.1.1": "Mailbox not found",
    "5.1.2": "Domain not found",
    "5.1.10": "Recipient address has no mail server",
    "5.2.1": "Mailbox disabled",
    "5.2.2": "Mailbox full",
    "5.4.1": "Recipient address rejected",
    "5.7.1": "Rejected by the recipient's server policy",
    "4.2.2": "Mailbox full (temporary)",
    "4.4.1": "No answer from the recipient's server",
    "4.4.7": "Delivery time expired",
}


@dataclass
class Incoming:
    kind: Literal["bounce", "auto_reply", "reply"]
    sender: str | None
    subject: str
    text: str
    refs: list[str] = field(default_factory=list)
    received_at: datetime | None = None
    bounce_kind: Literal["hard", "soft"] | None = None
    bounce_code: str | None = None
    bounce_reason: str | None = None
    bounce_recipient: str | None = None


def _text_of(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_subtype() == "html":
        content = re.sub(r"<[^>]+>", " ", content)
    return content.strip()


def _all_text(msg: EmailMessage) -> str:
    chunks = []
    for part in msg.walk():
        if part.get_content_maintype() == "text" or part.get_content_type() in (
            "message/delivery-status",
            "text/rfc822-headers",
        ):
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                chunks.append(payload.decode(errors="replace"))
            elif isinstance(part.get_payload(), list):
                chunks.extend(str(p) for p in part.get_payload())
        elif part.get_content_type() == "message/rfc822":
            for inner in part.get_payload() or []:
                chunks.append(str(inner))
    return "\n".join(chunks)


def _is_auto_reply(msg: EmailMessage) -> bool:
    auto = (msg.get("Auto-Submitted") or "").strip().lower()
    if auto and auto != "no":
        return True
    if msg.get("X-Autoreply") or msg.get("X-Autorespond") or msg.get("X-Auto-Response-Suppress"):
        return True
    if (msg.get("Precedence") or "").strip().lower() in ("auto_reply", "bulk", "junk"):
        return True
    return bool(_AUTO_SUBJECT.search(msg.get("Subject") or ""))


def _is_bounce(msg: EmailMessage, sender: str | None) -> bool:
    if msg.get_content_type() == "multipart/report" and "delivery-status" in (msg.get("Content-Type") or ""):
        return True
    local = (sender or "").partition("@")[0]
    return local in ("mailer-daemon", "postmaster") and bool(_BOUNCE_SUBJECT.search(msg.get("Subject") or ""))


def parse(raw: bytes) -> Incoming:
    msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    sender = normalize_email(next((a for _, a in getaddresses([msg.get("From", "")]) if a), None))
    subject = str(msg.get("Subject") or "")
    refs = _MSGID.findall(f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}")
    try:
        received = (
            parsedate_to_datetime(msg["Date"]).astimezone(UTC).replace(tzinfo=None) if msg["Date"] else None
        )
    except (TypeError, ValueError):
        received = None
    if _is_bounce(msg, sender):
        blob = _all_text(msg)
        code = _STATUS.search(blob)
        status = code.group(0) if code else None
        delayed = re.search(r"^Action:\s*delayed", blob, re.IGNORECASE | re.MULTILINE)
        kind: Literal["hard", "soft"] = "soft" if (status and status.startswith("4")) or delayed else "hard"
        recipient = re.search(
            r"^(?:Final|Original)-Recipient:\s*(?:rfc822;)?\s*(\S+)", blob, re.IGNORECASE | re.MULTILINE
        )
        diag = re.search(r"^Diagnostic-Code:\s*(?:smtp;)?\s*(.+)$", blob, re.IGNORECASE | re.MULTILINE)
        original = re.findall(r"^Message-ID:\s*(<[^>]+>)", blob, re.IGNORECASE | re.MULTILINE)
        reason = _REASONS.get(status or "") or (diag.group(1).strip()[:200] if diag else "Delivery failed")
        return Incoming(
            "bounce",
            sender,
            subject,
            blob[:2000],
            refs + original,
            received,
            kind,
            status,
            reason,
            normalize_email(recipient.group(1).strip("<>")) if recipient else None,
        )
    text = _text_of(msg)
    if _is_auto_reply(msg):
        return Incoming("auto_reply", sender, subject, text[:2000], refs, received)
    return Incoming("reply", sender, subject, text[:20000], refs, received)


# ---- matching -----------------------------------------------------------------------------------------


def match(session: Session, item: Incoming) -> m.Email | None:
    """The outreach email this message is about: by Message-ID first, then by address."""
    if item.refs:
        found = session.scalar(select(m.Email).where(m.Email.smtp_message_id.in_(item.refs)).limit(1))
        if found is not None:
            return found
    address = item.bounce_recipient if item.kind == "bounce" else item.sender
    if not address:
        return None
    return session.scalar(
        select(m.Email)
        .join(m.Prospect, m.Prospect.id == m.Email.prospect_id)
        .where(m.Prospect.email == address, m.Email.sent_at.is_not(None))
        .order_by(m.Email.sent_at.desc())
        .limit(1)
    )


# ---- classification -------------------------------------------------------------------------------------


class ReplyClass(BaseModel):
    status: Literal["ok", "not_ok", "not_interested", "stop", "upset"]
    demo_request: bool = False
    whatsapp_ok: bool = False
    summary: str = ""


TO_RESPONSE = {
    "ok": R.INTERESTED,
    "not_ok": R.REPLIED,
    "not_interested": R.NOT_INTERESTED,
    "stop": R.UNSUBSCRIBED,
    "upset": R.UPSET,
}
FROM_RULES = {
    R.INTERESTED: "ok",
    R.REPLIED: "not_ok",
    R.FOLLOW_UP_LATER: "not_ok",
    R.NOT_INTERESTED: "not_interested",
    R.UNSUBSCRIBED: "stop",
    R.UPSET: "upset",
}
CUSTOMER = {
    "ok": "Interested",
    "not_ok": "Little ok",
    "not_interested": "Not interested",
    "stop": "Not interested",
    "upset": "Not interested",
}


def customer_status(classification: str | None) -> str | None:
    """Interested / Little ok / Not interested (suppressed), from a stored response classification.
    An upset customer is suppressed too; the page flags it separately and it goes straight to a person."""
    return CUSTOMER.get(FROM_RULES.get(classification or "") or "")


async def classify(text: str, organisation: str, provider: Any | None) -> tuple[ReplyClass, str]:
    """(classification, by). Opt-outs by rules always; Claude for the rest when configured."""
    fresh = responses.fresh_text(text)
    rules = responses.classify(text)
    demo = bool(re.search(r"\bdemo\b", fresh, re.IGNORECASE))
    whatsapp = rules.wants_whatsapp
    if rules.status == R.UNSUBSCRIBED:
        return ReplyClass(status="stop", summary="Asked not to be contacted again."), "rules"
    if rules.status == R.UPSET:
        return ReplyClass(status="upset", summary="The customer is upset; a person takes over."), "rules"
    if provider is not None and not getattr(provider, "is_mock", True):
        system = (drafting.PROMPTS / "reply_classifier.md").read_text(encoding="utf-8")
        user = json.dumps({"organisation": organisation, "reply": fresh[:4000]}, ensure_ascii=False)
        try:
            result = await provider.complete(
                system=system, messages=[{"role": "user", "content": user}], schema=ReplyClass, max_tokens=300
            )
            return result.parsed, str(provider.name)[:32]
        except LLMError:
            log_.info("reply classifier unavailable; the rules decide")
    status = FROM_RULES.get(rules.status, "not_ok")
    if (
        rules.status == R.INTERESTED
        and rules.reason.startswith("asked to continue on WhatsApp")
        and "?" in fresh
    ):
        status = "not_ok"  # a question plus "WhatsApp is fine" is not yet a yes
    return ReplyClass(status=status, demo_request=demo, whatsapp_ok=whatsapp, summary=rules.reason), "rules"


# ---- applying -------------------------------------------------------------------------------------------

ACTOR = "mailbox"


def _event(email_row: m.Email, type_: str, detail: dict[str, Any], when: datetime | None) -> None:
    email_row.events.append(
        m.EmailEvent(type=type_, source="imap", detail=json.dumps(detail), occurred_at=when or utcnow())
    )


def suppress(
    session: Session,
    address: str | None,
    source: str,
    actor: str,
    note: str | None = None,
    prospect: m.Prospect | None = None,
) -> bool:
    """Adds the address to the suppression list (hashed) and stops every unsent email to it."""
    from app.services import emails as email_service

    h = email_hash(address)
    if h is None:
        return False
    exists = session.scalar(
        select(m.Unsubscribe.id).where(m.Unsubscribe.hash == h, m.Unsubscribe.revoked_at.is_(None))
    )
    if exists is None:
        session.add(
            m.Unsubscribe(
                hash=h,
                prospect_id=prospect.id if prospect else None,
                source=source,
                note=(note or "")[:255] or None,
            )
        )
    for p in session.scalars(select(m.Prospect).where(m.Prospect.email == normalize_email(address))):
        email_service.cancel_open(session, p, actor, f"suppressed ({source})")
        p.follow_up_at, p.next_reengage_at = None, None
        log(session, p, actor, "suppression.added", source=source, note=note)
    if prospect is None:
        log(session, None, actor, "suppression.added", source=source, note=note)
    return exists is None


def apply_bounce(session: Session, email_row: m.Email, item: Incoming) -> str:
    detail = {"kind": item.bounce_kind, "code": item.bounce_code, "reason": item.bounce_reason}
    prospect = email_row.prospect
    if item.bounce_kind == "hard":
        if email_row.status in (E.SMTP_ACCEPTED, E.DELIVERY_CONFIRMED, E.REPLIED):
            email_row.status = E.BOUNCED
        _event(email_row, "bounced", detail, item.received_at)
        log(session, prospect, ACTOR, "email.bounced", email_id=email_row.id, **detail)
        suppress(
            session,
            prospect.email,
            "hard_bounce",
            ACTOR,
            f"{item.bounce_code or ''} {item.bounce_reason}",
            prospect,
        )
        log(session, prospect, ACTOR, "sequence.stopped", reason="hard bounce")
        return "hard bounce"
    _event(email_row, "soft_bounce", detail, item.received_at)
    log(session, prospect, ACTOR, "email.soft_bounce", email_id=email_row.id, **detail)
    return "soft bounce"


def apply_auto_reply(session: Session, email_row: m.Email, item: Incoming) -> str:
    _event(
        email_row, "auto_reply", {"subject": item.subject[:200], "text": item.text[:300]}, item.received_at
    )
    log(session, email_row.prospect, ACTOR, "email.auto_reply", email_id=email_row.id)
    return "auto-reply"


def apply_reply(session: Session, email_row: m.Email, item: Incoming, result: ReplyClass, by: str) -> str:
    prospect = email_row.prospect
    if not prospect.phone and (phone := _PHONE.search(responses.fresh_text(item.text))):
        prospect.phone = phone.group(0)
        log(session, prospect, ACTOR, "prospect.phone_from_reply")
    if result.whatsapp_ok and not prospect.whatsapp_permission:
        prospect.whatsapp_permission = True
        prospect.consent_note = "said WhatsApp is fine in an email reply"
        log(session, prospect, ACTOR, "prospect.whatsapp_consent", source="email reply")
    try:
        response = responses.record(
            session,
            prospect.id,
            item.text,
            source="imap",
            actor=ACTOR,
            received_at=item.received_at,
            classification=TO_RESPONSE[result.status],
        )
    except Conflict as exc:
        return f"not recorded: {exc}"
    response.classified_by = by
    response.reason = ("demo request: " if result.demo_request else "") + (result.summary or response.reason)
    response.reason = response.reason[:255]
    # Every viewed lead's sequence pauses: no follow-up or re-engagement is scheduled.
    prospect.follow_up_at, prospect.next_reengage_at = None, None
    log(session, prospect, ACTOR, "sequence.paused", reason=f"reply ({result.status})")
    if result.status == "stop":
        suppress(session, prospect.email, "stop_reply", ACTOR, "replied stop", prospect)
    return f"reply ({result.status})"


def phone_ok(prospect: m.Prospect) -> bool:
    return normalize_phone(prospect.phone) is not None
