"""A person's approve or reject decision on a research result, and what may be sent to Outreach.

Only an approved result with a published email or phone may be sent. The approval is read from the
database each time, never from the caller, so a chat message or a hand-written request cannot
claim it.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow
from cargoflow_shared.logging import get_correlation_id
from cargoflow_shared.schemas import LeadPayload

from app import compliance
from app import models as m
from app.services import confidence

APPROVED, REJECTED = "approved", "rejected"
# Chosen by a person to be sent to the Outreach Agent, where it is approved ("Where approval happens: In the Outreach
# Agent"). It is a submission, not an approval: nothing is drafted or sent for it until it is approved there.
SUBMITTED = "submitted"
SENDING_DECISIONS = (APPROVED, SUBMITTED)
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
    """(email, phone) read from the organisation's own pages, each with its source in the evidence. A value known
    only from a directory or another secondary source is not a contact: it is shown as unconfirmed and never sent."""
    if company.source == "web":
        fields = (company.extra or {}).get("fields") or {}
        return tuple(f.get("value") if (f := fields.get(k) or {}).get("status") == "verified" else None for k in ("email", "phone"))
    people = list(session.scalars(select(m.DecisionMaker).where(m.DecisionMaker.company_id == company.id)))
    email = next((p.email for p in people if p.email and p.email_verified), None)
    return email, next((p.phone for p in people if p.phone and p.phone_verified), None)


def _any_contact(session: Session, company: m.CompanyFound) -> tuple[str | None, str | None]:
    """(email, phone) the row shows at all, confirmed or not: with neither there is nothing to approve."""
    if company.source == "web":
        fields = (company.extra or {}).get("fields") or {}
        return tuple((fields.get(k) or {}).get("value") for k in ("email", "phone"))
    return contacts(session, company)


def _proof(hit: dict[str, Any]) -> dict[str, Any]:
    return {k: hit.get(k) for k in ("source_url", "source_type", "fetched_at", "snippet", "method")}


def country_of(company: m.CompanyFound) -> str | None:
    return ((company.extra or {}).get("country") or None) if company.source == "web" else None


def sources(evidence: dict[str, Any] | None) -> list[str]:
    fields = ((evidence or {}).get("fields") or {}).values()
    found = [f.get(k) for f in fields for k in ("source_url", "also_listed_in")]
    return list(dict.fromkeys(url for url in found if url))


def checked_at(company: m.CompanyFound) -> datetime | None:
    raw = (company.extra or {}).get("checked_at") if company.source == "web" else None
    try:
        when = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None
    return when if when is None or when.tzinfo else when.replace(tzinfo=UTC)


def age_days(company: m.CompanyFound) -> float | None:
    when = checked_at(company)
    return None if when is None else (datetime.now(UTC) - when).total_seconds() / 86400


def is_stale(session: Session, company_id: int, days: float) -> bool:
    """Whether the stored result is older than the configured age and must be read again before it is sent."""
    company = session.get(m.CompanyFound, company_id)
    age = age_days(company) if company else None
    return age is not None and age > days


def blocker(session: Session, company: m.CompanyFound, result: m.ResearchResult) -> str | None:
    """Why this result can never be approved as it stands, or None if it can."""
    if result.status not in REVIEWABLE:
        return f"A result marked '{result.status}' cannot be approved or sent."
    if blocked := compliance.blocked_reason(country_of(company)):
        return blocked
    if company.source == "web" and (company.extra or {}).get("listed_only"):
        return f"Cannot be approved: {confidence.approvable(company.extra)}"
    if not any(_any_contact(session, company)):
        return "There is no email or phone for this organisation, so it cannot be approved or sent."
    if reason := confidence.approvable(company.extra if company.source == "web" else None):
        return f"Cannot be approved: {reason}"
    return None


def _require_sendable(session: Session, company: m.CompanyFound, result: m.ResearchResult) -> None:
    if reason := blocker(session, company, result):
        raise ReviewError(reason)


def set_decision(session: Session, company_id: int, decision: str, actor: str) -> m.ResearchResult:
    company, result = find(session, company_id)
    if decision in SENDING_DECISIONS:
        _require_sendable(session, company, result)
    if result.review_status != decision:
        result.review_status, result.reviewed_by, result.reviewed_at = decision, actor, utcnow()
    return result


def _run_title(session: Session, run_id: int | None) -> str | None:
    from app import workflow  # here: the workflow reads this module's neighbours

    run = session.get(m.ResearchRun, run_id) if run_id else None
    return workflow.title_of(run.query)[:255] if run and run.query else None


def outreach_payload(session: Session, company_id: int) -> dict[str, Any]:
    """What Outreach receives: the organisation, its public contacts, where each fact came from and
    how far it was checked. A later delete-my-data request does not recall copies already sent."""
    company, result = find(session, company_id)
    if result.review_status not in SENDING_DECISIONS:
        state = "was rejected" if result.review_status == REJECTED else "has not been approved"
        raise ReviewError(f"{company.name} {state}, so it cannot be sent to Outreach.")
    submitted = result.review_status == SUBMITTED
    _require_sendable(session, company, result)
    enrichment = session.get(m.CompanyEnrichment, company_id)
    evidence = (company.extra if company.source == "web" else None) or {}
    fields = evidence.get("fields") or {}
    email, phone = contacts(session, company)
    times = {f["source_url"]: f.get("fetched_at") for f in fields.values() if f and f.get("source_url")}
    value, reasons = confidence.score(evidence)
    fetched = evidence.get("checked_at")
    found = evidence.get("contacts") or {}
    primary = lambda hits: [h for h in hits if h.get("source_type", "primary") == "primary"]  # noqa: E731
    lead = LeadPayload(
        source_type="primary",  # _require_sendable has just checked it: the contact is on the organisation's own site
        country=evidence.get("country"),
        country_basis=evidence.get("country_basis"),
        compliance_note=compliance.note(evidence.get("country")),
        place=evidence.get("place"),
        emails=[{"value": h["value"], "kind": h.get("kind", "role"), "evidence": _proof(h)}
                for h in primary(found.get("emails", []))],
        phones=[{"value": h["value"], "evidence": _proof(h)} for h in primary(found.get("phones", []))],
        contact_role=evidence.get("contact_role"),
        organisation=company.name,
        organisation_type=enrichment.business_type if enrichment else None,
        city=company.city,
        address=(fields.get("address") or {}).get("value"),
        website=(enrichment.website if enrichment else None) or company.domain,
        email=email,
        phone=phone,
        sources=[{"url": url, "fetched_at": times.get(url) or fetched} for url in sources(evidence)],
        verified=True,  # approvable() above has just checked it
        run_id=company.run_id,
        run_title=_run_title(session, company.run_id),
        approval_status="pending_approval" if submitted else "approved",
        approved_by=None if submitted else result.reviewed_by,  # the person's own login, from the gateway
        approved_at=None if submitted else result.reviewed_at,
        submitted_by=result.reviewed_by if submitted else None,
        submitted_at=result.reviewed_at if submitted else None,
        correlation_id=get_correlation_id(),
        company_id=company.id,
        idempotency_key=f"research-lead:{company.id}",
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
            # Where every value came from: the page, when it was fetched, the exact words and the kind of source.
            "evidence": {k: {x: f.get(x) for x in ("value", "source_url", "source_type", "fetched_at", "snippet", "method", "note")}
                         for k, f in fields.items() if f and f.get("value")},
            "ranking": evidence.get("ranking"),
        },
        "details": f"/companies/{company.id}",
    }
