"""Assigning a lead to a salesperson, picking it up, and escalating when nobody does."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import AgentKit, KitError

from app import rules
from app.models import Assignment


class Contact(BaseModel):
    name: str | None = None
    role: str | None = None
    phone: str | None = None
    email: str | None = None


class LeadIn(BaseModel):
    """What the Handoff Agent is told about a lead. Every field except lead_id is optional on purpose."""

    lead_id: str = Field(min_length=1, max_length=64)
    company: str | None = Field(default=None, max_length=200)
    contact: Contact = Field(default_factory=Contact)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    score: int | None = Field(default=None, ge=0, le=100)
    score_reasons: list[str] = Field(default_factory=list, max_length=10)
    pains: list[str] = Field(default_factory=list, max_length=10, description="The lead's own words.")
    recording_link: str | None = Field(default=None, max_length=500)
    next_step: str | None = Field(default=None, max_length=300)
    language: str = Field(default="en", pattern="^(en|ta)$")


def naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value else None


def view(row: Assignment) -> dict[str, Any]:
    iso = lambda v: utc(v).isoformat() if v else None  # noqa: E731
    return {
        "lead_id": row.lead_id, "team": row.team, "owner": row.owner, "status": row.status, "brief": row.brief,
        "lead_message": row.lead_message, "deadline_at": iso(row.deadline_at), "escalate_at": iso(row.escalate_at),
        "demo_slot": {"start": iso(row.demo_start), "end": iso(row.demo_end), "status": "held (mock calendar)"},
        "slack_alerts": row.slack_alerts, "created_at": iso(row.created_at), "picked_up_at": iso(row.picked_up_at),
        "escalated_at": iso(row.escalated_at),
    }  # fmt: skip


def assign(kit: AgentKit, data: LeadIn, *, now: datetime | None = None, handoff_id: str | None = None,
           correlation_id: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Assigns the lead once. Asking again returns the first assignment and does nothing else (H7)."""
    now = rules.aware(now)
    cfg = rules.load_config()

    def go(s: Session) -> dict[str, Any]:
        existing = s.scalar(select(Assignment).where(Assignment.lead_id == data.lead_id))
        if existing is not None:
            return {**view(existing), "already_assigned": True}
        team_key = rules.team_for(data.city, data.state, cfg)
        team = cfg["teams"][team_key]
        taken = s.scalar(select(func.count(Assignment.id)).where(Assignment.team == team_key)) or 0
        owner = rules.pick_owner(team, taken)
        timing = rules.timing_for(now, cfg)
        start, end = rules.demo_slot(timing.deadline_at, cfg)
        brief = rules.build_brief(data.model_dump())
        message = rules.lead_message(owner, team["name"], timing.deadline_text, data.language)
        alert = {
            "channel": cfg["slack_channel"], "mock": True, "sent": False, "at": now.isoformat(),
            "text": f"New lead {brief['company']} ({data.lead_id}) for {owner or team['name']}. "
            f"Call {timing.deadline_text}. Score: {data.score if data.score is not None else rules.NOT_GIVEN}.",
        }  # fmt: skip
        row = Assignment(
            lead_id=data.lead_id, team=team_key, owner=owner, status="assigned", brief=brief, lead_message=message,
            deadline_at=naive(timing.deadline_at), escalate_at=naive(timing.escalate_at),
            demo_start=naive(start), demo_end=naive(end), slack_alerts=[alert], handoff_id=handoff_id,
            correlation_id=correlation_id, created_at=naive(now),
        )  # fmt: skip
        s.add(row)
        try:
            s.flush()
        except IntegrityError:  # two requests raced: the other one won
            s.rollback()
            winner = s.scalar(select(Assignment).where(Assignment.lead_id == data.lead_id))
            return {**view(winner), "already_assigned": True}
        kit.audit(s, "handoff-agent", "assignment.create", lead=data.lead_id, team=team_key, owner=owner)
        return {**view(row), "already_assigned": False}

    return kit.sync(go)


def pickup(kit: AgentKit, lead_id: str, owner: str | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    now = rules.aware(now)

    def go(s: Session) -> dict[str, Any]:
        row = s.scalar(select(Assignment).where(Assignment.lead_id == lead_id))
        if row is None:
            raise KitError(404, "This lead has not been assigned")
        if row.status == "picked_up":
            raise KitError(409, "This lead was already picked up")
        row.status, row.picked_up_at = "picked_up", naive(now)
        if owner:
            row.owner = owner[:100]
        kit.audit(s, "salesperson", "assignment.pickup", lead=lead_id, owner=row.owner)
        return view(row)

    return kit.sync(go)


async def check_escalations(kit: AgentKit, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Leads nobody picked up in time go to the sales head, once (H5)."""
    now = rules.aware(now)
    cfg = rules.load_config()

    def go(s: Session) -> list[dict[str, Any]]:
        due = s.scalars(
            select(Assignment).where(Assignment.status == "assigned", Assignment.escalate_at <= naive(now))
        ).all()
        out = []
        for row in due:
            head = cfg["sales_head"]
            row.status, row.escalated_at = "escalated", naive(now)
            row.slack_alerts = [*row.slack_alerts, {
                "channel": head["slack_channel"], "mock": True, "sent": False, "at": now.isoformat(),
                "text": f"No pickup for {row.brief['company']} ({row.lead_id}) after "
                f"{cfg['escalate_after_minutes']} minutes. {head['name']}, please step in.",
            }]  # fmt: skip
            kit.audit(s, "handoff-agent", "assignment.escalate", lead=row.lead_id, to=head["name"])
            out.append(view(row))
        return out

    escalated = kit.sync(go)
    for item in escalated:
        await kit.alert(f"No pickup for lead {item['lead_id']}; the sales head was alerted.")
    return escalated
