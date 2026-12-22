"""A person's approve or reject decision on a research result, and what may be sent to Outreach.

Only an approved result with a published email or phone may be sent. The approval is read from the
database each time, never from the caller, so a chat message or a hand-written request cannot
claim it.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow
from cargoflow_shared.logging import get_correlation_id
from cargoflow_shared.schemas import LeadPayload

from app import models as m
from app.services import confidence

APPROVED, REJECTED = "approved", "rejected"
# "Needs review" is here on purpose: a person looking at it is the review.
REVIEWABLE = ("Enriched", "Needs review")
LEAD_PREFIX = "R-"


class ReviewError(Exception):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def lead_id(company_id: int) -> str:
    return f"{LEAD_PREFIX}{company_id}"


def company_id_of(lead: str) -> int | None:
    number = lead.removeprefix(LEAD_PREFIX)
    return int(number) if lead.startswith(LEAD_PREFIX) and number.isdecimal() else None


def find(session: Session, company_id: int) -> tuple[m.CompanyFound, m.ResearchResult]:
    company = session.get(m.CompanyFound, company_id)
    result = session.scalar(select(m.ResearchResult).where(m.ResearchResult.company_id == company_id))
    if company is None or result is None:
        raise ReviewError("No such research result.", 404)
    return company, result


def contacts(session: Session, company: m.CompanyFound) -> tuple[str | None, str | None]:
    """(email, phone) read from the organisation's own pages, each with its source in the evidence."""
    if company.source == "web":
        fields = (company.extra or {}).get("fields") or {}
        return tuple((fields.get(k) or {}).get("value") for k in ("email", "phone"))
    people = list(session.scalars(select(m.DecisionMaker).where(m.DecisionMaker.company_id == company.id)))
    email = next((p.email for p in people if p.email and p.email_verified), None)
    return email, next((p.phone for p in people if p.phone and p.phone_verified), None)


def _proof(hit: dict[str, Any]) -> dict[str, Any]:
    return {k: hit.get(k) for k in ("source_url", "fetched_at", "snippet", "method")}


def sources(evidence: dict[str, Any] | None) -> list[str]:
    fields = ((evidence or {}).get("fields") or {}).values()
    found = [f.get(k) for f in fields for k in ("source_url", "also_listed_in")]
    return list(dict.fromkeys(url for url in found if url))


def blocker(session: Session, company: m.CompanyFound, result: m.ResearchResult) -> str | None:
    """Why this result can never be approved as it stands, or None if it can."""
    if result.status not in REVIEWABLE:
        return f"A result marked '{result.status}' cannot be approved or sent."
    if not any(contacts(session, company)):
        return "There is no email or phone for this organisation, so it cannot be approved or sent."
    if reason := confidence.approvable(company.extra if company.source == "web" else None):
        return f"Cannot be approved: {reason}"
    return None


def _require_sendable(session: Session, company: m.CompanyFound, result: m.ResearchResult) -> None:
    if reason := blocker(session, company, result):
        raise ReviewError(reason)


def set_decision(session: Session, company_id: int, decision: str, actor: str) -> m.ResearchResult:
    company, result = find(session, company_id)
    if decision == APPROVED:
        _require_sendable(session, company, result)
    if result.review_status != decision:
        result.review_status, result.reviewed_by, result.reviewed_at = decision, actor, utcnow()
    return result


def outreach_payload(session: Session, company_id: int) -> dict[str, Any]:
    """What Outreach receives: the organisation, its public contacts, where each fact came from and
    how far it was checked. A later delete-my-data request does not recall copies already sent."""
    company, result = find(session, company_id)
    if result.review_status != APPROVED:
        state = "was rejected" if result.review_status == REJECTED else "has not been approved"
        raise ReviewError(f"{company.name} {state}, so it cannot be sent to Outreach.")
    _require_sendable(session, company, result)
    enrichment = session.get(m.CompanyEnrichment, company_id)
    evidence = (company.extra if company.source == "web" else None) or {}
    fields = evidence.get("fields") or {}
    email, phone = contacts(session, company)
    value, reasons = confidence.score(evidence)
    fetched = evidence.get("checked_at")
    found = evidence.get("contacts") or {}
    lead = LeadPayload(
        place=evidence.get("place"),
        emails=[{"value": h["value"], "kind": h.get("kind", "role"), "evidence": _proof(h)}
                for h in found.get("emails", [])],
        phones=[{"value": h["value"], "evidence": _proof(h)} for h in found.get("phones", [])],
        contact_role=evidence.get("contact_role"),
        organisation=company.name,
        organisation_type=enrichment.business_type if enrichment else None,
        city=company.city,
        address=(fields.get("address") or {}).get("value"),
        website=(enrichment.website if enrichment else None) or company.domain,
        email=email,
        phone=phone,
        sources=[{"url": url, "fetched_at": fetched} for url in sources(evidence)],
        verified=True,  # approvable() above has just checked it
        run_id=company.run_id,
        approved_by=result.reviewed_by,
        approved_at=result.reviewed_at,
        correlation_id=get_correlation_id(),
        company_id=company.id,
    )
    return lead.model_dump(mode="json") | {
        # Kept beside the shared lead for the Outreach intake that already reads them.
        "company": company.name,
        "category": lead.organisation_type,
        "coordinates": evidence.get("coordinates"),
        "verification": {
            "status": result.status,
            "confidence": value,
            "reasons": reasons,
            "retrieved_at": fetched,
            "fields": {k: f.get("status") for k, f in fields.items()},
        },
        "details": f"/companies/{company.id}",
    }
