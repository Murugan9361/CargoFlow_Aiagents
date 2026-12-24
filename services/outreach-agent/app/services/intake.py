"""Prospect intake: a Research Agent event in, a validated and de-duplicated lead out. Nothing else creates one.

The event is either a lead a person approved in Research (stored `approved`, drafted as before) or a submission
(stored `pending_approval`): a submission is not an approval, so it is stored and nothing is drafted for it.

Nothing is invented. A missing field stays empty and, if it is required, the prospect is parked as
`incomplete` for a person to review. The source record is stored unchanged in `raw_research`.
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models as m
from app.services import origin as origin_
from app.services.common import as_naive, log, normalize_email, normalize_phone, valid_email

SECTORS = (
    "Logistics",
    "Manufacturing",
    "Healthcare",
    "Retail",
    "E-commerce",
    "Automotive",
    "Technology",
    "Pharmaceuticals",
    "Food & Beverage",
    "Textiles",
    "Chemicals",
    "Electronics",
    "Agriculture",
    "Construction",
)
_ALIASES = {
    "ecommerce": "E-commerce",
    "e commerce": "E-commerce",
    "online retail": "E-commerce",
    "pharma": "Pharmaceuticals",
    "fmcg": "Food & Beverage",
    "food": "Food & Beverage",
    "it": "Technology",
    "software": "Technology",
    "tech": "Technology",
    "auto": "Automotive",
    "hospital": "Healthcare",
    "medical": "Healthcare",
    "apparel": "Textiles",
    "garments": "Textiles",
    # The Research Agent's business types are all logistics companies.
    "forwarder": "Logistics",
    "freight forwarder": "Logistics",
    "cha": "Logistics",
    "customs broker": "Logistics",
    "nvocc": "Logistics",
    "3pl": "Logistics",
    "courier": "Logistics",
    "shipping": "Logistics",
}
# Used only when the source gives no sector; the result is marked `inferred`.
_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    (sector, re.compile(pattern, re.IGNORECASE))
    for sector, pattern in [
        (
            "Logistics",
            r"\b(freight|forwarder|logistics|cargo|shipping|courier|customs|warehous\w*|3pl|nvocc)\b",
        ),
        ("Healthcare", r"\b(hospital|clinic|healthcare|diagnostic\w*|medical devices?)\b"),
        ("Pharmaceuticals", r"\b(pharma\w*|drug|formulation\w*|api manufactur\w*)\b"),
        ("E-commerce", r"\b(e-?commerce|online store|marketplace seller|d2c)\b"),
        ("Retail", r"\b(retail\w*|supermarket\w*|store chain)\b"),
        ("Automotive", r"\b(automotive|auto parts|auto components?|vehicle\w*)\b"),
        ("Electronics", r"\b(electronics?|pcb\w*|semiconductor\w*)\b"),
        ("Textiles", r"\b(textile\w*|garment\w*|apparel|spinning mill)\b"),
        ("Chemicals", r"\b(chemical\w*|pigment\w*|resin\w*)\b"),
        ("Food & Beverage", r"\b(food\w*|beverage\w*|fmcg|dairy|spices?)\b"),
        ("Manufacturing", r"\b(manufactur\w*|factory|fabricat\w*|engineering works|castings?)\b"),
        ("Technology", r"\b(software|saas|it services|technology)\b"),
    ]
]


class ProspectIn(BaseModel):
    """A prospect as the Research Agent (or a person) supplies it. Only company_name is structurally required."""

    prospect_id: str | None = Field(default=None, max_length=64, description="The Research lead id (R-…)")
    research_company_id: int | None = Field(default=None, gt=0)
    company_name: str = Field(min_length=1, max_length=255)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_role: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    website: str | None = Field(default=None, max_length=255)
    sector: str | None = Field(default=None, max_length=64)
    location: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    research_summary: str | None = Field(default=None, max_length=5000)
    lead_source: str = Field(default="research_agent", max_length=64)
    email_permission: bool | None = None
    whatsapp_permission: bool = False
    consent_note: str | None = Field(default=None, max_length=255)

    @field_validator("*", mode="before")
    @classmethod
    def strip(cls, v: Any) -> Any:
        return v.strip() or None if isinstance(v, str) else v


def identify_sector(given: str | None, *texts: str | None) -> tuple[str, str]:
    """(sector, source). Uses what the source said; infers from its own text only if it said nothing."""
    if given:
        key = given.strip().lower()
        for sector in SECTORS:
            if sector.lower() == key:
                return sector, "research"
        for word in (key, key.removesuffix("s")):  # real searches use plurals, such as "hospitals"
            if word in _ALIASES:
                return _ALIASES[word], "research"
        return given.strip()[:64].title(), "research"
    blob = " ".join(t for t in texts if t)
    for sector, pattern in _KEYWORDS:
        if pattern.search(blob):
            return sector, "inferred"
    return "Unclassified", "unknown"


def domain_of(website: str | None) -> str | None:
    if not website:
        return None
    host = urlparse(website if "//" in website else f"//{website}").hostname or ""
    return host.lower().removeprefix("www.") or None


def published_field(company: dict[str, Any], name: str) -> dict[str, Any]:
    """A field the Research Agent read from a real company's website or listing: value, status and source_url."""
    return ((company.get("evidence") or {}).get("fields") or {}).get(name) or {}


def from_event(lead: "origin_.ResearchEvent", lead_id: str | None = None) -> ProspectIn:
    """The lead exactly as the Research Agent's approved event describes it. Nothing is added or guessed."""
    email = lead.email or next((e.get("value") for e in lead.emails if e.get("value")), None)
    phone = lead.phone or next((p.get("value") for p in lead.phones if p.get("value")), None)
    facts = [f"Address: {lead.address}." if lead.address else "", f"Website: {lead.website}." if lead.website else ""]
    return ProspectIn(
        prospect_id=lead_id,
        research_company_id=lead.company_id,
        company_name=lead.organisation,
        contact_role=lead.contact_role,
        email=email,
        phone=phone,
        website=lead.website,
        sector=lead.organisation_type,
        location=lead.city or lead.place,
        description=f"Organisation type (Research Agent): {lead.organisation_type}" if lead.organisation_type else None,
        research_summary=" ".join(f for f in facts if f) or None,
        lead_source="research_agent:web",
    )


def validate(data: ProspectIn) -> list[str]:
    problems = []
    if not data.company_name:
        problems.append("company name is missing")
    if not data.email:
        problems.append("business email is missing")
    elif not valid_email(normalize_email(data.email)):
        problems.append("business email is not a valid address")
    if data.phone and normalize_phone(data.phone) is None:
        problems.append("phone number is not valid (kept for review, not used)")
    return problems


def _find_existing(session: Session, data: ProspectIn) -> m.Prospect | None:
    """The same source record delivered again: return it instead of creating anything."""
    if data.research_company_id:
        found = session.scalar(
            select(m.Prospect).where(m.Prospect.research_company_id == data.research_company_id)
        )
        if found:
            return found
    if data.prospect_id:
        return session.scalar(select(m.Prospect).where(m.Prospect.external_ref == data.prospect_id))
    return None


def _find_duplicate(session: Session, data: ProspectIn, email: str | None) -> m.Prospect | None:
    """A different source record for a prospect we already have."""
    clauses = []
    if email:
        clauses.append(m.Prospect.email == email)
    domain = domain_of(data.website)
    if domain:
        clauses.append(
            (func.lower(m.Prospect.company_name) == data.company_name.lower())
            & (m.Prospect.website.ilike(f"%{domain}%"))
        )
    if not clauses:
        return None
    query = (
        select(m.Prospect)
        .where(or_(*clauses), m.Prospect.intake_status != m.IntakeStatus.DUPLICATE)
        .order_by(m.Prospect.id)
        .limit(1)
    )
    return session.scalar(query)


def _moment(value: Any) -> datetime | None:
    """An ISO time stored in the origin as the naive UTC the database keeps."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return as_naive(datetime.fromisoformat(value))
    except ValueError:
        return None


def approval_of(origin: dict[str, Any]) -> dict[str, Any]:
    """The approval columns of a new lead, from its origin. A submission waits for a person in the Outreach Agent;
    a lead a person approved in Research is approved, by that person, when the event says."""
    run = origin.get("run_id")
    common: dict[str, Any] = {
        "research_run_id": run if isinstance(run, int) and not isinstance(run, bool) and run > 0 else None,
        "run_title": origin.get("run_title"),
    }
    if origin.get("approval_status") == m.ApprovalStatus.PENDING:
        return common | {
            "approval_status": m.ApprovalStatus.PENDING,
            "submitted_by": (origin.get("submitted_by") or "")[:100] or None,
            "submitted_at": _moment(origin.get("submitted_at")),
        }
    return common | {
        "approval_status": m.ApprovalStatus.APPROVED,
        "approved_by": (origin.get("approved_by") or "")[:100] or None,
        "approved_at": _moment(origin.get("approved_at")),
    }


def _again(session: Session, existing: m.Prospect, origin: dict[str, Any], actor: str) -> None:
    """The same lead delivered again. A resubmission (it carries a reason) changes nothing about the lead, whatever
    its status: it only leaves a note, once per resubmission."""
    reason = origin.get("resubmit_reason")
    if not reason:
        return
    key = origin.get("idempotency_key")
    seen = session.scalars(select(m.Activity.detail).where(m.Activity.prospect_id == existing.id,
                                                          m.Activity.action == "submission.resubmitted"))  # fmt: skip
    if any((d or {}).get("idempotency_key") == key for d in seen):
        return
    log(session, existing, actor, "submission.resubmitted", text=f"resubmitted: {reason}", reason=reason,
        idempotency_key=key, approval_status=existing.approval_status)  # fmt: skip


def receive(
    session: Session,
    data: ProspectIn,
    *,
    origin: dict[str, Any],
    raw: dict[str, Any] | None = None,
    actor: str = "research_agent",
) -> tuple[m.Prospect, bool]:
    """Stores one lead. Returns (lead, created). Safe to call again with the same source record.

    `origin` is the proof it came from the Research Agent (app/services/origin.py). Without a complete one nothing
    is stored: there is no other way to create a lead."""
    if not origin_.is_genuine(origin):
        raise ValueError("A lead can only be created from a complete approved event of the Research Agent")
    if existing := _find_existing(session, data):
        _again(session, existing, origin, actor)
        return existing, False

    email = normalize_email(data.email)
    sector, sector_source = identify_sector(
        data.sector, data.description, data.research_summary, data.company_name
    )
    problems = validate(data)
    blocking = [p for p in problems if "kept for review" not in p]
    duplicate = _find_duplicate(session, data, email)

    if duplicate is not None:
        status = m.IntakeStatus.DUPLICATE
    elif blocking:
        status = m.IntakeStatus.INCOMPLETE
    else:
        status = m.IntakeStatus.VALID

    prospect = m.Prospect(
        research_company_id=data.research_company_id,
        external_ref=data.prospect_id,
        company_name=data.company_name,
        contact_name=data.contact_name,
        contact_role=data.contact_role,
        email=email,
        phone=data.phone,
        website=data.website,
        sector=sector,
        sector_source=sector_source,
        location=data.location,
        description=data.description,
        research_summary=data.research_summary,
        lead_source=data.lead_source,
        email_permission=data.email_permission,
        whatsapp_permission=data.whatsapp_permission,
        consent_note=data.consent_note,
        raw_research=raw if raw is not None else data.model_dump(mode="json"),
        research_origin=origin,
        **approval_of(origin),
        intake_status=status,
        validation_errors=problems,
        duplicate_of_id=duplicate.id if duplicate else None,
    )
    session.add(prospect)
    try:
        session.flush()
    except IntegrityError:
        # Another worker stored the same source record first.
        session.rollback()
        if existing := _find_existing(session, data):
            _again(session, existing, origin, actor)
            return existing, False
        raise
    log(session, prospect, actor, "prospect.received", intake_status=status, sector=sector,
        sector_source=sector_source, problems=problems, approval_status=prospect.approval_status,
        duplicate_of=duplicate.id if duplicate else None)  # fmt: skip
    return prospect, True
