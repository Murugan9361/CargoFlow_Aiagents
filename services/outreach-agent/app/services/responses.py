"""Customer responses: classify a real reply into one case and do what that case requires.

Cases: interested, follow_up_later, not_interested, unsubscribed, upset, and `replied` when the rules cannot
tell (a person then picks the case). Customer status: interested is "Interested"; replied and follow_up_later
are "Little ok"; not_interested and unsubscribed are "Not interested" (the address is suppressed). An upset
reply stops every automatic message and goes to a person at once. No response is not a reply: the scheduler
detects it (mark_no_response).
"""

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.models import EventType
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.models import EmailStatus as E
from app.models import Qualification as Q
from app.models import ResponseStatus as R
from app.services import emails as email_service
from app.services import handoffs
from app.services.common import Conflict, NotFound, as_naive, email_hash, emit, get_prospect, log

CLASSES = (R.INTERESTED, R.FOLLOW_UP_LATER, R.NOT_INTERESTED, R.UNSUBSCRIBED, R.REPLIED, R.UPSET)

_QUOTE_START = re.compile(r"^\s*(?:On .+wrote:|-{2,}\s*Original Message|From:\s|Sent from my)", re.IGNORECASE)
_UNSUBSCRIBE = re.compile(
    r"\b(?:unsubscribe|opt(?:-| )?out|remove (?:me|us|my (?:email|address))|take (?:me|us) off"
    r"|stop (?:emailing|mailing|contacting|sending)|do not (?:email|contact)|don'?t (?:email|contact))\b",
    re.IGNORECASE,
)
# The CRM emails say "just reply 'stop'": a reply that is only that word (and maybe "please") opts out.
_STOP_ONLY = re.compile(r"^\W*(?:please\W+)?stop(?:\W+(?:please|it|emailing|now))?\W*$", re.IGNORECASE)
_NOT_INTERESTED = re.compile(
    r"\b(?:not interested|no,? thanks?|no thank you|not (?:a fit|relevant|required|needed)|not looking"
    r"|(?:do not|don'?t) need|(?:already )?have an? (?:[\w-]+ ){0,2}(?:partner|provider|vendor|supplier)"
    r"|not for us|please don'?t follow up|we(?:'re| are) (?:all )?set)\b",
    re.IGNORECASE,
)
# A request to be contacted later. A date alone ("a demo next week") is not one: it needs a deferral cue.
_LATER = re.compile(
    r"\b(?:later|next (?:quarter|year)|after (?:diwali|pongal|the (?:holidays|festival|quarter|budget))"
    r"|in (?:\d+|a few|few|two|three|six) months?|busy|not (?:right )?now|not at the moment"
    r"|get back(?: to (?:me|us))?|reach (?:back )?out(?: again)?|touch base|circle back|follow up (?:in|after|next)"
    r"|contact (?:me|us)(?: again)? (?:in|after|next|around|on))\b",
    re.IGNORECASE,
)
_INTERESTED = re.compile(
    r"\b(?:interested|demo|meeting|schedule|set up (?:a )?call|call me|give me a call"
    r"|let'?s (?:talk|connect|discuss|meet)"
    r"|sounds (?:good|interesting)|tell me more|more (?:details|information|info)|send (?:me |us )?(?:the )?details"
    r"|quote|quotation|pricing|price|rates?|proposal|contract|happy to (?:talk|chat|discuss)|keen|speak with)\b",
    re.IGNORECASE,
)
# An upset customer: angry, complaining or threatening. Checked before everything except an opt-out.
_UPSET = re.compile(
    r"\b(?:spam(?:ming)?|harass\w*|annoy\w*|angry|furious|ridiculous|disgusting|pathetic|rubbish|nonsense"
    r"|how (?:did|do) you get (?:my|our)|who gave you (?:my|our)|report (?:you|this)|complain\w*|legal action"
    r"|lawyer|police|cyber ?cell|fed up|sick of|shut up|stop bothering|leave (?:me|us) alone)\b",
    re.IGNORECASE,
)
_WHATSAPP = re.compile(r"\bwhats\s?app\b", re.IGNORECASE)
_NUMBER_WORDS = {"a": 1, "one": 1, "two": 2, "three": 3, "a few": 3, "few": 3}
_IN_N = re.compile(r"\bin (\d+|a few|few|a|one|two|three) (day|week|month)s?\b", re.IGNORECASE)
_NEXT = re.compile(r"\bnext (week|month|quarter|year)\b", re.IGNORECASE)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_MONTH = re.compile(r"\b(" + "|".join(calendar.month_name[1:]) + r")\b", re.IGNORECASE)


@dataclass(frozen=True)
class Classification:
    status: str
    reason: str
    follow_up_at: datetime | None = None
    wants_whatsapp: bool = False
    trigger: str | None = None  # why the Handoff Agent is involved (a trigger from agent_flow.json)


def fresh_text(text: str) -> str:
    """Only what the prospect wrote now. Our own emails contain 'unsubscribe' in the footer."""
    kept = []
    for line in text.splitlines():
        if _QUOTE_START.match(line):
            break
        if not line.lstrip().startswith(">"):
            kept.append(line)
    return "\n".join(kept).strip()


def requested_date(text: str, now: datetime) -> datetime | None:
    """The date the prospect asked for, if the text states one. Nothing is guessed beyond what is written."""
    if match := _ISO.search(text):
        try:
            return datetime(int(match[1]), int(match[2]), int(match[3]), 9, 0)
        except ValueError:
            return None
    if match := _DMY.search(text):
        try:
            return datetime(int(match[3]), int(match[2]), int(match[1]), 9, 0)
        except ValueError:
            return None
    if match := _IN_N.search(text):
        n = int(match[1]) if match[1].isdigit() else _NUMBER_WORDS[match[1].lower()]
        days = {"day": 1, "week": 7, "month": 30}[match[2].lower()] * n
        return now + timedelta(days=days)
    if match := _NEXT.search(text):
        return now + timedelta(days={"week": 7, "month": 30, "quarter": 90, "year": 365}[match[1].lower()])
    if match := _MONTH.search(text):
        month = [m.lower() for m in calendar.month_name].index(match[1].lower())
        year = now.year if month > now.month else now.year + 1
        return datetime(year, month, 1, 9, 0)
    return None


def _trigger(text: str) -> str:
    if re.search(r"\b(?:price|pricing|quote|quotation|rates?|cost)\b", text, re.IGNORECASE):
        return "asks_price"
    if re.search(r"\bcontract\b", text, re.IGNORECASE):
        return "asks_contract"
    if re.search(r"\b(?:demo|meeting|schedule|call)\b", text, re.IGNORECASE):
        return "asks_demo"
    return "asks_person"


def classify(text: str, now: datetime | None = None) -> Classification:
    now = now or utcnow()
    fresh = fresh_text(text)
    whatsapp = bool(_WHATSAPP.search(fresh))
    if match := _UPSET.search(fresh):
        return Classification(R.UPSET, f"upset ({match.group(0)})", trigger="upset")
    if _UNSUBSCRIBE.search(fresh) or _STOP_ONLY.match(fresh):
        return Classification(R.UNSUBSCRIBED, "asked not to be contacted")
    later = _LATER.search(fresh)
    when = requested_date(fresh, now) if later else None
    if later and (when or not _NOT_INTERESTED.search(fresh)):
        reason = f"asked to be contacted later ({later.group(0)})"
        return Classification(R.FOLLOW_UP_LATER, reason, when, whatsapp)
    if match := _NOT_INTERESTED.search(fresh):
        return Classification(R.NOT_INTERESTED, f"declined ({match.group(0)})")
    if match := _INTERESTED.search(fresh):
        return Classification(
            R.INTERESTED, f"showed interest ({match.group(0)})", None, whatsapp, _trigger(fresh)
        )
    if whatsapp:
        return Classification(R.INTERESTED, "asked to continue on WhatsApp", None, True, "asks_person")
    return Classification(R.REPLIED, "reply could not be classified by the rules; a person should read it")


def _sent_email(prospect: m.Prospect) -> m.Email | None:
    sent = [e for e in prospect.emails if e.status in m.SENT_EMAIL and e.sent_at]
    return max(sent, key=lambda e: e.sent_at) if sent else None


def record(
    session: Session,
    prospect_id: int,
    text: str,
    *,
    source: str,
    actor: str,
    received_at: datetime | None = None,
    classification: str | None = None,
    follow_up_at: datetime | None = None,
) -> m.Response:
    """Stores a real reply and applies its case. `classification` lets a person override the rules."""
    prospect = get_prospect(session, prospect_id, lock=True)
    replied_to = _sent_email(prospect)
    if replied_to is None:
        raise Conflict("No email has been sent to this prospect, so there is nothing to reply to")
    result = classify(text)
    if classification is not None:
        if classification not in CLASSES:
            raise Conflict(f"classification must be one of: {', '.join(CLASSES)}")
        result = Classification(
            classification,
            f"set by {actor}",
            as_naive(follow_up_at) or result.follow_up_at,
            result.wants_whatsapp,
            result.trigger or (_trigger(text) if classification == R.INTERESTED else None),
        )
    response = m.Response(
        prospect_id=prospect.id,
        email_id=replied_to.id,
        text=text,
        source=source,
        classification=result.status,
        reason=result.reason[:255],
        classified_by="rules" if classification is None else actor[:32],
        follow_up_at=result.follow_up_at,
        wants_whatsapp=result.wants_whatsapp,
        received_at=as_naive(received_at) or utcnow(),
    )
    prospect.responses.append(response)
    if replied_to.status in (E.SIMULATED, E.SMTP_ACCEPTED, E.DELIVERY_CONFIRMED):
        replied_to.status = E.REPLIED
    replied_to.events.append(
        m.EmailEvent(
            type="replied",
            source=source,
            detail=f"response {result.status}",
            occurred_at=response.received_at,
        )
    )
    session.flush()
    log(session, prospect, actor, "response.recorded", response_id=response.id, classification=result.status,
        reason=result.reason, source=source)  # fmt: skip
    emit(
        session, EventType.LEAD_REPLY_RECEIVED, prospect_id=prospect.id, channel="email", intent=result.status
    )
    apply(session, prospect, result, actor, response)
    return response


def reclassify(
    session: Session,
    response_id: int,
    classification: str,
    actor: str,
    follow_up_at: datetime | None = None,
) -> m.Response:
    response = session.get(m.Response, response_id)
    if response is None:
        raise NotFound("Response not found")
    if classification not in CLASSES:
        raise Conflict(f"classification must be one of: {', '.join(CLASSES)}")
    prospect = get_prospect(session, response.prospect_id, lock=True)
    if prospect.response_status == R.UNSUBSCRIBED:
        raise Conflict(
            "This prospect unsubscribed. Only renewed permission from the prospect can change that."
        )
    latest = prospect.responses[-1]
    if latest.id != response.id:
        raise Conflict("Only the latest response decides the prospect's case")
    before = response.classification
    response.classification = classification
    response.classified_by = actor[:32]
    response.reason = f"changed by {actor} from {before}"
    response.follow_up_at = as_naive(follow_up_at) or (
        response.follow_up_at if classification == R.FOLLOW_UP_LATER else None
    )
    log(
        session,
        prospect,
        actor,
        "response.reclassified",
        response_id=response.id,
        before=before,
        after=classification,
    )
    result = Classification(
        classification,
        response.reason,
        response.follow_up_at,
        response.wants_whatsapp,
        _trigger(response.text) if classification == R.INTERESTED else None,
    )
    apply(session, prospect, result, actor, response)
    return response


def apply(
    session: Session, prospect: m.Prospect, result: Classification, actor: str, response: m.Response
) -> None:
    """Moves the prospect into its case and stops or schedules whatever the case requires."""
    prospect.response_status = result.status
    prospect.wants_whatsapp = prospect.wants_whatsapp or result.wants_whatsapp
    prospect.next_reengage_at = None  # any reply ends re-engagement
    email_service.cancel_open(session, prospect, actor, f"prospect responded: {result.status}")

    if result.status == R.UNSUBSCRIBED:
        unsubscribe(session, prospect, source="reply", actor=actor, note=f"response {response.id}")
    elif result.status == R.NOT_INTERESTED:
        # Not interested is suppressed like a stop: no agent contacts the address again.
        unsubscribe(session, prospect, source="not_interested", actor=actor, note=f"response {response.id}")
        prospect.response_status = R.NOT_INTERESTED
        log(session, prospect, actor, "outreach.stopped", reason="not interested")
    elif result.status == R.UPSET:
        # Every automatic message stops (the address is suppressed for every agent) and a person takes over now.
        unsubscribe(session, prospect, source="upset_reply", actor=actor, note=f"response {response.id}")
        prospect.response_status = R.UPSET
        for row in prospect.handoffs:
            if row.target == "whatsapp" and row.status in ("pending", "blocked", "failed"):
                row.status, row.detail = "cancelled", "customer upset: automatic messages stopped"
        handoffs.queue(session, prospect, "handoff", actor, trigger="upset")
        log(session, prospect, actor, "outreach.stopped", reason="upset customer: handed over at once")
    elif result.status == R.FOLLOW_UP_LATER:
        prospect.follow_up_at = result.follow_up_at
        log(session, prospect, actor, "follow_up.scheduled" if result.follow_up_at else "follow_up.date_needed",
            follow_up_at=result.follow_up_at.isoformat() if result.follow_up_at else None)  # fmt: skip
        # Little ok: the WhatsApp Agent builds trust (only with a number and consent; else Email only).
        handoffs.queue(session, prospect, "whatsapp", actor)
    elif result.status == R.INTERESTED:
        prospect.follow_up_at = None
        prospect.qualification_status = Q.QUALIFIED
        handoffs.queue(session, prospect, "handoff", actor, trigger=result.trigger or "asks_person")
    else:
        # Little ok (questions or unsure): the WhatsApp Agent builds trust, and a person can read the reply.
        handoffs.queue(session, prospect, "whatsapp", actor)
        log(session, prospect, actor, "response.needs_review", response_id=response.id)


def unsubscribe(
    session: Session, prospect: m.Prospect, *, source: str, actor: str, note: str | None = None
) -> None:
    """Records the opt-out against the address itself, so it holds for every record with that address."""
    prospect.response_status = R.UNSUBSCRIBED
    prospect.qualification_status = Q.DISQUALIFIED
    prospect.follow_up_at = None
    prospect.next_reengage_at = None
    email_service.cancel_open(session, prospect, actor, "unsubscribed")
    h = email_hash(prospect.email)
    if (
        h
        and session.scalar(
            select(m.Unsubscribe.id).where(m.Unsubscribe.hash == h, m.Unsubscribe.revoked_at.is_(None))
        )
        is None
    ):
        session.add(m.Unsubscribe(hash=h, prospect_id=prospect.id, source=source, note=note))
    for email in prospect.emails:
        if email.status in (
            E.SIMULATED,
            E.SMTP_ACCEPTED,
            E.DELIVERY_CONFIRMED,
            E.REPLIED,
        ) and email == _sent_email(prospect):
            email.status = E.UNSUBSCRIBED
    log(session, prospect, actor, "prospect.unsubscribed", source=source)


def reactivate(session: Session, prospect_id: int, permission_evidence: str, actor: str) -> m.Prospect:
    """Only when the prospect independently gave renewed permission. The evidence is kept in history."""
    prospect = get_prospect(session, prospect_id, lock=True)
    if prospect.response_status not in (R.UNSUBSCRIBED, R.NOT_INTERESTED):
        raise Conflict("Only an unsubscribed or not-interested prospect needs reactivation")
    h = email_hash(prospect.email)
    for row in session.scalars(
        select(m.Unsubscribe).where(m.Unsubscribe.hash == h, m.Unsubscribe.revoked_at.is_(None))
    ):
        row.revoked_at, row.revoked_reason = utcnow(), permission_evidence[:255]
    before = prospect.response_status
    prospect.response_status = R.REPLIED
    prospect.qualification_status = Q.NOT_QUALIFIED
    prospect.consent_note = f"renewed permission: {permission_evidence}"[:255]
    log(session, prospect, actor, "prospect.reactivated", before=before, evidence=permission_evidence)
    return prospect
