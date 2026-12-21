"""Follow-ups: who gets what and when. Sending is simulated (mock adapter) and only ever happens with
consent, approved content, no opt-out and inside business hours."""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import ActionError, AgentKit, KitError
from cargoflow_shared.agent_kit.guards import detect_triggers
from cargoflow_shared.profile import active_profile

from app.models import NurtureLead, NurtureMessage, NurtureOptOut, NurtureReply

STEP_DAYS = {"normal": 2, "long": 14}
STOP = re.compile(r"\b(stop|unsubscribe|opt[- ]?out|do not (contact|message)|don'?t (contact|message))\b", re.I)
MOCK = "MOCK adapter: nothing was really sent"


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def in_hours(at: datetime) -> bool:
    """Is this UTC-naive time inside the active profile's business hours?"""
    h = active_profile().business_hours
    local = at.replace(tzinfo=UTC).astimezone(ZoneInfo(h.tz))
    return local.isoweekday() in h.days and h.start <= local.strftime("%H:%M") < h.end


class LeadIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    company: str = Field(default="", max_length=200)
    contact: str = Field(default="", max_length=120)
    language: str = Field(default="", max_length=30)
    track: str = Field(default="normal", pattern="^(normal|long)$")
    consent: bool | None = None
    source: str = Field(default="manual", max_length=20)
    summary: str = Field(default="", max_length=1000)


class MessageIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=1000)
    day: int = Field(default=3, ge=1, le=90)


class ReplyIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=2000)


class OptOutIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="Asked to stop", max_length=300)


def lead_view(r: NurtureLead) -> dict[str, Any]:
    return {
        "id": r.id, "lead_id": r.lead_id, "company": r.company, "contact": r.contact, "language": r.language,
        "track": r.track, "step": r.step, "next_send_at": iso(r.next_send_at), "status": r.status,
        "consent": r.consent, "source": r.source, "summary": r.summary, "last_reply": r.last_reply,
        "created_at": iso(r.created_at),
    }  # fmt: skip


def message_view(r: NurtureMessage) -> dict[str, Any]:
    return {
        "id": r.id, "lead_id": r.lead_id, "content": r.content, "day": r.day, "work_item_id": r.work_item_id,
        "status": r.status, "scheduled_for": iso(r.scheduled_for), "sent_at": iso(r.sent_at),
        "created_at": iso(r.created_at),
    }  # fmt: skip


def refresh_messages(kit: AgentKit, s: Session) -> None:
    """A message follows its work item: approved or rejected by a person."""
    for r in s.scalars(select(NurtureMessage).where(NurtureMessage.status.in_(("draft", "approved")))):
        w = s.get(kit.m.WorkItem, r.work_item_id) if r.work_item_id else None
        if w and w.status in ("approved", "rejected") and r.status != w.status and r.status == "draft":
            r.status = w.status


def _upsert(s: Session, d: LeadIn) -> tuple[NurtureLead, bool]:
    row = s.scalar(select(NurtureLead).where(NurtureLead.lead_id == d.lead_id))
    if row:
        return row, False
    row = NurtureLead(
        lead_id=d.lead_id, company=d.company, contact=d.contact, language=d.language, track=d.track,
        consent=d.consent, source=d.source, summary=d.summary,
        next_send_at=now() + timedelta(days=STEP_DAYS[d.track]),
    )  # fmt: skip
    if s.scalar(select(NurtureOptOut).where(NurtureOptOut.lead_id == d.lead_id)):
        row.status = "opted_out"
    s.add(row)
    s.flush()
    return row, True


async def intake(kit: AgentKit, d: LeadIn) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        row, new = _upsert(s, d)
        return {**lead_view(row), "already_listed": not new}

    return await kit.db(go)


async def sync_inbox(kit: AgentKit) -> int:
    """Pulls leads other agents passed here. Long nurture when the pass says so."""
    m = kit.m

    def go(s: Session) -> int:
        added = 0
        for x in s.query(m.InboxItem).filter(m.InboxItem.status == "waiting").all():
            p = x.payload or {}
            long = "long" in str(p.get("track") or p.get("route") or "") or "long_nurture" in str(x.reason or "")
            _, new = _upsert(s, LeadIn(
                lead_id=x.lead_id, company=str(p.get("company") or ""), contact=str(p.get("contact") or ""),
                language=str(p.get("language") or ""), track="long" if long else "normal",
                consent=p.get("consent") if isinstance(p.get("consent"), bool) else None,
                source=str(x.from_agent)[:20], summary=str(p.get("summary") or x.reason or "")[:1000],
            ))  # fmt: skip
            x.status, x.processed_at = "done", now()
            added += new
        return added

    return await kit.db(go)


async def draft_message(kit: AgentKit, d: MessageIn) -> dict[str, Any]:
    try:
        item = kit.save_work_item(  # the price guard runs here
            "nurture_message", f"Follow-up day {d.day}", {"lead_id": d.lead_id, "day": d.day, "message": d.content},
            lead_id=d.lead_id,
        )
    except ActionError as e:
        raise KitError(422, str(e)) from e

    def go(s: Session) -> dict[str, Any]:
        if not s.scalar(select(NurtureLead).where(NurtureLead.lead_id == d.lead_id)):
            raise KitError(404, "That lead is not in Nurture")
        row = NurtureMessage(lead_id=d.lead_id, content=d.content, day=d.day, work_item_id=item["id"])
        s.add(row)
        s.flush()
        return message_view(row)

    return await kit.db(go)


async def send_due(kit: AgentKit, at: datetime | None = None) -> dict[str, Any]:
    """Simulated send. Skips (and says why) anything that is not allowed."""
    at = at or now()
    hours = in_hours(at)

    def go(s: Session) -> dict[str, Any]:
        refresh_messages(kit, s)
        sent, skipped = [], []
        for lead in s.scalars(select(NurtureLead).where(NurtureLead.status == "active")):
            if lead.next_send_at and lead.next_send_at > at:
                continue
            if s.scalar(select(NurtureOptOut).where(NurtureOptOut.lead_id == lead.lead_id)):
                skipped.append({"lead_id": lead.lead_id, "why": "opted out"})
            elif lead.consent is not True:
                skipped.append({"lead_id": lead.lead_id, "why": "no consent on record"})
            elif not hours:
                skipped.append({"lead_id": lead.lead_id, "why": "outside business hours"})
            else:
                msg = s.scalar(
                    select(NurtureMessage).where(NurtureMessage.lead_id == lead.lead_id, NurtureMessage.status == "approved")
                    .order_by(NurtureMessage.id)
                )  # fmt: skip
                if msg is None:
                    skipped.append({"lead_id": lead.lead_id, "why": "no approved message"})
                    continue
                msg.status, msg.sent_at, msg.scheduled_for = "sent", at, lead.next_send_at
                lead.step += 1
                lead.next_send_at = at + timedelta(days=STEP_DAYS[lead.track])
                kit.audit(s, "agent", "nurture.send", lead_id=lead.lead_id, message_id=msg.id, mock=True)
                sent.append({"lead_id": lead.lead_id, "message_id": msg.id})
        return {"sent": sent, "skipped": skipped, "adapter": MOCK}

    return await kit.db(go)


async def opt_out(kit: AgentKit, d: OptOutIn) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        row = s.scalar(select(NurtureOptOut).where(NurtureOptOut.lead_id == d.lead_id))
        if row is None:
            s.add(NurtureOptOut(lead_id=d.lead_id, reason=d.reason))
        lead = s.scalar(select(NurtureLead).where(NurtureLead.lead_id == d.lead_id))
        if lead:
            lead.status, lead.next_send_at = "opted_out", None
        kit.audit(s, "agent", "nurture.opt_out", lead_id=d.lead_id)
        return {"lead_id": d.lead_id, "opted_out": True}

    return await kit.db(go)


async def reply(kit: AgentKit, d: ReplyIn) -> dict[str, Any]:
    """A lead wrote back: stop sending, then stop for good, escalate, or re-score."""
    if STOP.search(d.text):
        await opt_out(kit, OptOutIn(lead_id=d.lead_id, reason=f"Reply: {d.text[:200]}"))
        route, trigger, passed = "opt_out", None, None
    else:
        triggers = detect_triggers(d.text)
        route, trigger = ("handoff", triggers[0]) if triggers else ("qualifier", None)
        passed = await kit.pass_lead(
            lead_id=d.lead_id, to=route, trigger=trigger,
            reason="Lead replied to a follow-up" + (f" ({trigger})" if trigger else ""),
            payload={"summary": d.text[:500], "reply": d.text[:500]},
        )  # fmt: skip

    def go(s: Session) -> dict[str, Any]:
        lead = s.scalar(select(NurtureLead).where(NurtureLead.lead_id == d.lead_id))
        if lead:
            lead.last_reply = d.text
            if route != "opt_out":
                lead.status, lead.next_send_at = "replied", None
        r = NurtureReply(lead_id=d.lead_id, text=d.text, routed_to=route, trigger=trigger,
                         detail={"handoff_id": (passed or {}).get("id")})  # fmt: skip
        s.add(r)
        s.flush()
        return {"id": r.id, "lead_id": d.lead_id, "routed_to": route, "trigger": trigger}

    return await kit.db(go)


async def stats(kit: AgentKit) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        refresh_messages(kit, s)
        leads = list(s.scalars(select(NurtureLead)))
        msgs = list(s.scalars(select(NurtureMessage)))
        replies = list(s.scalars(select(NurtureReply)))
        sent = sum(1 for x in msgs if x.status == "sent")
        engaged = {r.lead_id for r in replies if r.routed_to != "opt_out"}
        return {
            "leads": len(leads), "active": sum(1 for x in leads if x.status == "active"),
            "long_track": sum(1 for x in leads if x.track == "long"),
            "sent": sent, "waiting_approval": sum(1 for x in msgs if x.status == "draft"),
            "replies": len(replies), "reply_rate": round(100 * len(engaged) / sent) if sent else None,
            "opt_outs": s.query(NurtureOptOut).count(),
            "by_status": [{"name": k, "value": v} for k, v in Counter(x.status for x in leads).items()],
            "by_track": [{"name": k, "value": v} for k, v in Counter(x.track for x in leads).items()],
            "replies_by_route": [{"name": k, "value": v} for k, v in Counter(r.routed_to for r in replies).items()],
            "adapter": MOCK,
        }  # fmt: skip

    return await kit.db(go)
