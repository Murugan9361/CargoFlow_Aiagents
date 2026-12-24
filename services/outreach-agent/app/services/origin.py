"""A lead enters Outreach in one way only: the event the Research Agent publishes after a person approved the row.

This module reads that event and either returns the lead with its origin (the proof it came from Research) or says
exactly why it was refused. Nothing else in this service creates a lead: there is no import, no manual add and no
CSV. The origin is stored on the lead (`research_origin`) and checked at startup.

A lead is genuine only if its origin holds: the Research event id (the hand-off id), the Research run, the
idempotency key, the evidence (the pages its contacts were read from), and who vouched for it and when: either the
person who approved it in the Research Agent (approved_by, approved_at) or the submission that sends it here to be
approved in this service (submitted_by, submitted_at, approval_status "pending_approval"). A submission is not an
approval: nothing is drafted or sent for it until a person approves it in Outreach.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

SOURCE = "research"
MIN_ORIGIN_KEYS = ("handoff_id", "run_id", "idempotency_key", "evidence")


class Rejected(Exception):
    """The event is not a lead from the Research Agent. `str()` is the reason, shown in Events."""


class Evidence(BaseModel):
    model_config = ConfigDict(extra="ignore")
    url: str = Field(min_length=1)
    fetched_at: str | None = None


class ResearchEvent(BaseModel):
    """The body of a Research hand-off (cargoflow_shared LeadPayload, as the Research Agent sends it)."""

    model_config = ConfigDict(extra="ignore")

    organisation: str = Field(min_length=1, max_length=255)
    organisation_type: str | None = None
    place: str | None = None
    city: str | None = None
    address: str | None = None
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    emails: list[dict[str, Any]] = Field(default_factory=list)
    phones: list[dict[str, Any]] = Field(default_factory=list)
    contact_role: str | None = None
    sources: list[Evidence] = Field(min_length=1)
    country: str | None = None
    verified: bool
    run_id: int = Field(gt=0)
    approved_by: str | None = None
    approved_at: datetime | None = None
    approval_status: str | None = None  # "pending_approval" for a submission, approved in Outreach
    submitted_by: str | None = None
    submitted_at: datetime | None = None
    run_title: str | None = None  # "Hospitals in Madurai": what the Research run was asked
    resubmit_reason: str | None = None  # only on a resubmission: why the lead was sent again
    correlation_id: str | None = None
    company_id: int | None = None
    idempotency_key: str = Field(min_length=1)

    @model_validator(mode="after")
    def _vouched_for(self) -> "ResearchEvent":
        approved = bool(self.approved_by and self.approved_at)
        submitted = bool(self.submitted_by and self.submitted_at and self.approval_status == "pending_approval")
        if not (approved or submitted):
            raise ValueError("it has neither a Research approval (approved_by, approved_at) nor a submission "
                             "(submitted_by, submitted_at, approval_status pending_approval)")
        return self

    @field_validator("verified")
    @classmethod
    def _verified(cls, value: bool) -> bool:
        if not value:
            raise ValueError("the lead is not marked verified")
        return value


def run_title(lead: ResearchEvent) -> str | None:
    """The title the Research run gave itself, else "<organisation type> in <city>"; None if neither is known."""
    given = (lead.run_title or "").strip()
    if given:
        return given[:255]
    kind, where = (lead.organisation_type or "").strip(), (lead.city or lead.place or "").strip()
    if kind and where:
        return f"{kind[:1].upper()}{kind[1:]} in {where}"[:255]
    return None


def _reason(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        where = ".".join(str(x) for x in err["loc"]) or "event"
        parts.append(f"{where}: {err['msg']}")
    return "; ".join(parts[:6])


def read(event: dict[str, Any]) -> tuple[ResearchEvent, dict[str, Any]]:
    """The hand-off as the kit stores it ({handoff_id, lead_id, from, to, payload, ...}) -> (lead, origin).

    Raises Rejected with the reason when it is not a complete approved lead from the Research Agent."""
    if event.get("from") != SOURCE:
        raise Rejected(f"it came from {event.get('from') or 'an unknown source'}, not from the Research Agent")
    if not event.get("handoff_id"):
        raise Rejected("it has no Research event id (handoff_id)")
    body = event.get("payload")
    if not isinstance(body, dict) or not body:
        raise Rejected("it carries no lead data")
    try:
        lead = ResearchEvent.model_validate(body)
    except ValidationError as exc:
        raise Rejected("it is incomplete: " + _reason(exc)) from None
    if not (lead.email or lead.phone or lead.emails or lead.phones):
        raise Rejected("it has no email and no phone read from the organisation's website")
    origin = {
        "source": SOURCE,
        "handoff_id": str(event["handoff_id"]),
        "lead_id": event.get("lead_id"),
        "run_id": lead.run_id,
        "approved_by": lead.approved_by,
        "approved_at": lead.approved_at.isoformat() if lead.approved_at else None,
        "approval_status": lead.approval_status or "approved",
        "submitted_by": lead.submitted_by,
        "submitted_at": lead.submitted_at.isoformat() if lead.submitted_at else None,
        "idempotency_key": lead.idempotency_key,
        "run_title": run_title(lead),
        "organisation_type": lead.organisation_type,
        "place": lead.place or lead.city,
        "resubmit_reason": (lead.resubmit_reason or "").strip()[:255] or None,
        "correlation_id": lead.correlation_id or event.get("correlation_id"),
        "company_id": lead.company_id,
        "evidence": {
            "sources": [s.model_dump(exclude_none=True) for s in lead.sources],
            "emails": lead.emails,
            "phones": lead.phones,
            "verification": body.get("verification"),
        },
    }
    return lead, origin


def is_genuine(origin: Any) -> bool:
    """True only for an origin that holds every part of the proof."""
    if not isinstance(origin, dict) or origin.get("source") != SOURCE:
        return False
    for key in MIN_ORIGIN_KEYS:
        if not origin.get(key):
            return False
    vouched = (origin.get("approved_by") and origin.get("approved_at")) or (
        origin.get("submitted_by") and origin.get("submitted_at"))
    evidence = origin["evidence"]
    return bool(vouched) and isinstance(evidence, dict) and bool(evidence.get("sources"))


def from_research(proof: Any) -> bool:
    """A Research origin exists, even if its record is incomplete (a lead kept as UNCERTAIN by the cleanup)."""
    return isinstance(proof, dict) and proof.get("source") == SOURCE and bool(proof.get("handoff_id"))


def foreign_leads(session: Any) -> list[int]:
    """Ids of leads that do not hold a complete Research origin. There must be none."""
    from sqlalchemy import select

    from app import models as m

    rows = session.execute(select(m.Prospect.id, m.Prospect.research_origin)).all()
    return [pid for pid, proof in rows if not from_research(proof)]


class ForeignLeads(RuntimeError):
    """The leads table holds a row that did not come from the Research Agent."""


def check_startup(session: Any) -> None:
    """Fails loudly at startup if any lead lacks a Research origin (dummy, imported or hand-made data)."""
    found = foreign_leads(session)
    if found:
        raise ForeignLeads(
            f"{len(found)} lead(s) in this service did not come from the Research Agent (first ids: {found[:5]}). "
            "Run the cleanup (python -m app.cleanup dry-run) and remove them; the service will not start until they are gone."
        )


def line(origin: dict[str, Any] | None) -> str | None:
    """"From Research run 73, approved by owner on 23 Dec" for the lead's page."""
    if not is_genuine(origin):
        if from_research(origin):
            return "From the Research Agent, but its record is incomplete: kept, not trusted"
        return None
    assert origin is not None
    if origin.get("approved_by"):
        when = datetime.fromisoformat(str(origin["approved_at"]))
        return f"From Research run {origin['run_id']}, approved by {origin['approved_by']} on {when.day} {when:%b}"
    when = datetime.fromisoformat(str(origin["submitted_at"]))
    return f"From Research run {origin['run_id']}, submitted by {origin['submitted_by']} on {when.day} {when:%b}"
