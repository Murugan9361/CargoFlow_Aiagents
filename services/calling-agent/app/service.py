"""The calling queue: permission check, call outcome, and the route each outcome takes.

Nothing here dials a phone. The voice call and the calendar are mocks until real adapters are connected;
the rules (consent first, two tries, escalate on a trigger) are real and run in code, not in the model.
"""

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import AgentKit, KitError
from cargoflow_shared.agent_kit.actions import check_call_permission
from cargoflow_shared.profile import active_profile

from app.models import Call, CallSetting

MAX_ATTEMPTS = 2
RETRY_AFTER = timedelta(minutes=60)
ON_TIME = timedelta(minutes=5)
ESCALATIONS = {
    "price": "asks_price", "demo": "asks_demo", "contract": "asks_contract",
    "person": "asks_person", "upset": "upset", "unanswered": "cannot_answer_twice",
}  # fmt: skip
Outcome = Literal["connected", "no_answer", "busy", "wrong_number", "callback"]
FINAL = {"escalated", "routed", "connected", "wrong_number"}


class LeadIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    company: str = ""
    contact: str = ""
    phone: str = ""
    language: str = ""
    consent: bool | None = None
    asked_for_call: bool | None = None
    dnd: bool | None = None
    summary: str = ""
    source: str = "manual"
    role: str = ""
    city: str = ""
    industry: str = ""
    staff: str = ""
    pain: str = ""
    consent_note: str = ""


class Turn(BaseModel):
    who: Literal["ai", "lead"]
    text: str = Field(min_length=1, max_length=2000)


class OutcomeIn(BaseModel):
    outcome: Outcome
    summary: str = ""
    duration_s: int = Field(default=0, ge=0)
    callback_at: datetime | None = None
    escalate: Literal["price", "demo", "contract", "person", "upset", "unanswered"] | None = None
    facts: dict[str, Any] = Field(default_factory=dict)
    transcript: list[Turn] = Field(default_factory=list)
    demo_at: datetime | None = None  # a demo booked on this call (only with "connected")
    owner: str = ""  # who will give the demo

    @field_validator("callback_at", "demo_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        """Stored as UTC without a zone, like every other time here. A zone-less value is taken as UTC."""
        return v.astimezone(UTC).replace(tzinfo=None) if v is not None and v.tzinfo else v


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def demo_reminder(r: Call) -> str | None:
    if r.demo_at is None:
        return None
    left = r.demo_at - now()
    return "sent" if left <= timedelta(0) else "due_soon" if left <= timedelta(hours=24) else "not_yet"


def outcome_label(r: Call) -> str:
    if r.demo_at is not None:
        return "Demo booked"
    return {
        "connected": "Connected", "escalated": "Passed to a person", "callback": "Callback booked",
        "no_answer": "No answer, retry", "routed": "Passed to Nurture", "wrong_number": "Wrong number",
        "blocked": "No permission", "calling": "Calling", "queued": "Waiting",
    }.get(r.status, r.status)  # fmt: skip


def view(r: Call) -> dict[str, Any]:
    return {
        "id": r.id, "lead_id": r.lead_id, "company": r.company, "contact": r.contact, "phone": r.phone,
        "language": r.language, "consent": r.consent, "asked_for_call": r.asked_for_call, "dnd": r.dnd,
        "permission_reason": r.permission_reason, "status": r.status, "source": r.source,
        "chat_summary": r.chat_summary, "outcome": r.outcome, "call_summary": r.call_summary, "facts": r.facts,
        "duration_s": r.duration_s, "attempts": r.attempts, "callback_at": iso(r.callback_at),
        "calendar": r.calendar, "routed_to": r.routed_to, "handoff_id": r.handoff_id,
        "created_at": iso(r.created_at), "called_at": iso(r.called_at),
        "role": r.role, "city": r.city, "industry": r.industry, "staff": r.staff, "pain": r.pain,
        "consent_note": r.consent_note, "transcript": r.transcript or [], "demo_at": iso(r.demo_at),
        "demo_owner": r.demo_owner, "demo_calendar": None if r.demo_at is None else ("held" if r.demo_owner else "pending"),
        "demo_reminder": demo_reminder(r), "first_called_at": iso(r.first_called_at), "retry_at": iso(r.retry_at),
        "due_by": iso(r.created_at + ON_TIME) if r.created_at else None, "outcome_label": outcome_label(r),
    }  # fmt: skip


def permission(r: Call) -> tuple[bool, str]:
    return check_call_permission(r.consent, r.asked_for_call, r.dnd, india=active_profile().compliance.india)


async def _route(kit: AgentKit, row_id: int, to: str, reason: str, trigger: str | None, payload: dict[str, Any]) -> None:
    """Passes the lead along an allowed connection, then records where it went."""
    lead = await kit.db(lambda s: s.get(Call, row_id).lead_id)
    sent = await kit.pass_lead(lead_id=lead, to=to, reason=reason, trigger=trigger, payload=payload, actor="calling-agent")

    def mark(s: Session) -> None:
        r = s.get(Call, row_id)
        r.routed_to, r.handoff_id = to, sent["id"]

    await kit.db(mark)


async def intake(kit: AgentKit, data: LeadIn) -> dict[str, Any]:
    """Queues a lead once. A lead with no permission is blocked at once and goes to Nurture."""

    def go(s: Session) -> tuple[dict[str, Any], int | None]:
        existing = s.scalar(select(Call).where(Call.lead_id == data.lead_id))
        if existing is not None:
            return {**view(existing), "already_queued": True}, None
        row = Call(lead_id=data.lead_id, company=data.company, contact=data.contact, phone=data.phone,
                   language=data.language, consent=data.consent, asked_for_call=data.asked_for_call, dnd=data.dnd,
                   source=data.source, chat_summary=data.summary, role=data.role, city=data.city,
                   industry=data.industry, staff=data.staff, pain=data.pain, consent_note=data.consent_note)  # fmt: skip
        ok, reason = permission(row)
        row.permission_reason, row.status = reason, "queued" if ok else "blocked"
        s.add(row)
        s.flush()
        kit.audit(s, "calling-agent", "call.queue", lead=data.lead_id, allowed=ok, reason=reason)
        return {**view(row), "already_queued": False}, None if ok else row.id

    out, blocked_id = await kit.db(go)
    if blocked_id is not None:
        await _route(kit, blocked_id, "nurture", out["permission_reason"], None, {"reason": "no calling permission"})
        out = await get(kit, blocked_id)
    return out


async def get(kit: AgentKit, call_id: int) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        r = s.get(Call, call_id)
        if r is None:
            raise KitError(404, "No such call")
        return view(r)

    return await kit.db(go)


async def sync_inbox(kit: AgentKit) -> int:
    """Pulls the leads the WhatsApp Agent passed here into the queue. Returns how many were new."""
    m = kit.m

    def read(s: Session) -> list[dict[str, Any]]:
        rows = s.query(m.InboxItem).filter(m.InboxItem.status == "waiting", m.InboxItem.from_agent == "whatsapp").all()
        return [{"id": x.id, "lead_id": x.lead_id, "payload": x.payload or {}, "reason": x.reason} for x in rows]

    waiting = await kit.db(read)
    added = 0
    for item in waiting:
        p = item["payload"]
        res = await intake(kit, LeadIn(
            lead_id=item["lead_id"], company=str(p.get("company", "")), contact=str(p.get("contact", "")),
            phone=str(p.get("phone", "")), language=str(p.get("language", "")),
            consent=p.get("consent"), asked_for_call=p.get("asked_for_call", True),
            summary=str(p.get("summary") or item["reason"] or ""), source="whatsapp",
            role=str(p.get("role", "")), city=str(p.get("city", "")), industry=str(p.get("industry", "")),
            staff=str(p.get("staff", "")), pain=str(p.get("pain", "")), consent_note=str(p.get("consent_note", "")),
        ))  # fmt: skip
        added += 0 if res.get("already_queued") else 1

        def done(s: Session, i: int = item["id"]) -> None:
            row = s.get(m.InboxItem, i)
            row.status, row.processed_at = "done", now()

        await kit.db(done)
    return added


async def record_outcome(kit: AgentKit, call_id: int, data: OutcomeIn) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        r = s.get(Call, call_id)
        if r is None:
            raise KitError(404, "No such call")
        if r.status in FINAL or r.status == "blocked":
            raise KitError(409, f"This lead is {r.status}; no more calls")
        ok, reason = permission(r)  # checked again before every dial
        if not ok:
            r.status, r.permission_reason = "blocked", reason
            return {"blocked": reason, "id": r.id}
        if data.demo_at is not None and data.outcome != "connected":
            raise KitError(422, "A demo can only be booked on a connected call")
        r.attempts += 1
        r.called_at, r.outcome, r.duration_s = now(), data.outcome, data.duration_s
        r.first_called_at = r.first_called_at or r.called_at
        r.retry_at = None
        if data.transcript:
            r.transcript = [t.model_dump() for t in data.transcript]
        if data.demo_at is not None:
            r.demo_at, r.demo_owner = data.demo_at, data.owner.strip()
        r.call_summary, r.facts = data.summary, {**(r.facts or {}), **data.facts}
        r.permission_reason = reason
        if data.escalate:
            r.status = "escalated"
        elif data.outcome == "connected":
            r.status = "connected"
        elif data.outcome == "callback":
            if data.callback_at is None:
                raise KitError(422, "A callback needs a time")
            r.status, r.callback_at = "callback", data.callback_at
            r.calendar = {"mock": True, "booked": False, "slot": iso(data.callback_at), "note": "Calendar is a mock"}
        elif data.outcome == "wrong_number":
            r.status = "wrong_number"
        else:  # no_answer or busy
            r.status = "no_answer" if r.attempts < MAX_ATTEMPTS else "routed"
            if r.status == "no_answer":
                r.retry_at = r.called_at + RETRY_AFTER
        kit.audit(s, "calling-agent", "call.outcome", lead=r.lead_id, outcome=data.outcome, status=r.status)
        return {"id": r.id, "status": r.status, "payload": {"summary": data.summary, "facts": r.facts, "call_id": r.id}}

    res = await kit.db(go)
    if "blocked" in res:
        await _route(kit, call_id, "nurture", res["blocked"], None, {"reason": "no calling permission"})
        return await get(kit, call_id)
    if data.escalate:
        await _route(kit, call_id, "handoff", f"Lead raised: {data.escalate}", ESCALATIONS[data.escalate], res["payload"])
    elif res["status"] == "connected":
        await _route(kit, call_id, "qualifier", "Call summary for scoring", None, res["payload"])
    elif res["status"] == "routed":
        await _route(kit, call_id, "nurture", f"Not reached after {MAX_ATTEMPTS} tries", None, res["payload"])
    return await get(kit, call_id)


async def dial(kit: AgentKit, call_id: int) -> dict[str, Any]:
    """Starts a call. Permission is checked again first. No phone is dialled: the voice adapter is a mock."""

    def go(s: Session) -> dict[str, Any]:
        r = s.get(Call, call_id)
        if r is None:
            raise KitError(404, "No such call")
        if r.status not in ("queued", "no_answer", "calling"):
            raise KitError(409, f"This lead is {r.status}; it cannot be called")
        ok, reason = permission(r)
        if not ok:
            r.status, r.permission_reason = "blocked", reason
            return {"blocked": reason}
        r.status = "calling"
        kit.audit(s, "calling-agent", "call.dial.mock", lead=r.lead_id)
        return {"ok": True}

    res = await kit.db(go)
    if "blocked" in res:
        await _route(kit, call_id, "nurture", res["blocked"], None, {"reason": "no calling permission"})
    return await get(kit, call_id)


async def delete_recording(kit: AgentKit, call_id: int) -> dict[str, Any]:
    """Data deletion on request: the transcript is removed, the call record stays."""

    def go(s: Session) -> None:
        r = s.get(Call, call_id)
        if r is None:
            raise KitError(404, "No such call")
        r.transcript = []
        kit.audit(s, "calling-agent", "recording.delete", lead=r.lead_id)

    await kit.db(go)
    return await get(kit, call_id)


async def get_settings(kit: AgentKit) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        row = s.get(CallSetting, 1)
        return {"auto_call": True if row is None else row.auto_call, "voice": "mock"}

    return await kit.db(go)


async def set_auto_call(kit: AgentKit, on: bool) -> dict[str, Any]:
    def go(s: Session) -> None:
        row = s.get(CallSetting, 1)
        if row is None:
            s.add(CallSetting(id=1, auto_call=on))
        else:
            row.auto_call = on
        kit.audit(s, "calling-agent", "settings.auto_call", on=on)

    await kit.db(go)
    return await get_settings(kit)


async def stats(kit: AgentKit) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        rows = list(s.scalars(select(Call)))
        placed = [r for r in rows if r.attempts > 0]
        connected = [r for r in rows if r.outcome == "connected" or r.status in ("connected", "escalated")]
        today = now().date()
        days = [(today - timedelta(days=i)) for i in range(6, -1, -1)]
        per_day = Counter(r.called_at.date() for r in placed if r.called_at)
        out = Counter(r.outcome for r in placed if r.outcome)
        durations = [r.duration_s for r in connected if r.duration_s]
        asked_today = [r for r in rows if r.created_at and r.created_at.date() == today]
        timed = [r for r in rows if r.first_called_at and r.created_at]
        on_time = [r for r in timed if r.first_called_at - r.created_at <= ON_TIME]
        demos = [r for r in rows if r.demo_at is not None]
        langs = Counter((r.language or "Not set") for r in placed)
        recent = sorted(placed, key=lambda r: r.called_at or r.created_at, reverse=True)[:5]
        return {
            "queued": sum(r.status in ("queued", "calling", "no_answer") for r in rows),
            "blocked": sum(r.status == "blocked" for r in rows),
            "placed": sum(r.attempts for r in rows),
            "connected": len(connected),
            "connect_rate": round(100 * len(connected) / len(placed)) if placed else None,
            "avg_duration_s": round(sum(durations) / len(durations)) if durations else None,
            "callbacks": sum(r.status == "callback" for r in rows),
            "escalated": sum(r.status == "escalated" for r in rows),
            "per_day": [{"day": d.strftime("%a"), "value": per_day.get(d, 0)} for d in days],
            "outcomes": [{"name": k.replace("_", " "), "value": v} for k, v in out.most_common()],
            "total": len(rows),
            "requests_today": len(asked_today),
            "requests_today_whatsapp": sum(r.source == "whatsapp" for r in asked_today),
            "called_in_5min": len(on_time),
            "on_time_pct": round(100 * len(on_time) / len(timed)) if timed else None,
            "demos": len(demos),
            "demo_rate": round(100 * len(demos) / len(connected)) if connected else None,
            "week_calls": sum(per_day.get(d, 0) for d in days),
            "by_language": [{"name": k, "value": v} for k, v in langs.most_common()],
            "recent": [{"company": r.company or r.lead_id, "language": r.language or "Not set",
                        "outcome": outcome_label(r)} for r in recent],  # fmt: skip
        }

    return await kit.db(go)
