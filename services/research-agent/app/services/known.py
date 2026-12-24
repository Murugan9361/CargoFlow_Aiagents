"""Organisations a search met that were already saved, and where each one is now.

A search skips an organisation it already holds (same website) and saves a second one as a duplicate (same phone,
address or name). Neither is lost: this module joins them to the earlier record, its run, its contacts and whether
it was sent to the Outreach Agent, so the page and the chat can show them instead of an empty result.
Everything is read from the database. Nothing is guessed.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.clock import ist_stamp
from app.services import review
from app.services.fit import Status


def _contact(hit: dict[str, Any]) -> dict[str, Any]:
    return {"value": hit.get("value"), "source_url": hit.get("source_url"), "snippet": (hit.get("snippet") or "")[:300]}


def _passes(session: Session, company_ids: list[int]) -> dict[int, tuple[str, datetime | None]]:
    """Each company's pass to Outreach: ("sent" | "pending_delivery", when). The latest sent pass wins."""
    from app.kit import kit  # here, not at the top: the kit imports this module's neighbours

    if not company_ids:
        return {}
    log = kit.m.HandoffLog
    wanted = {review.lead_id(i): i for i in company_ids}
    found: dict[int, tuple[str, datetime | None]] = {}
    rows = session.execute(
        select(log.lead_id, log.status, log.created_at)
        .where(log.lead_id.in_(wanted), log.to_target == "outreach", log.status.in_(("sent", "pending_delivery")))
        .order_by(log.created_at)
    )
    for lead, status, at in rows:
        company_id = wanted[lead]
        if status == "sent" or company_id not in found:
            found[company_id] = (status, at)
    return found


def _earlier(session: Session, run: m.ResearchRun) -> dict[int, tuple[m.CompanyFound, str, dict[str, Any] | None]]:
    """The earlier records this run met: {company id: (company, what matched, how this run found it)}."""
    found: dict[int, tuple[m.CompanyFound, str, dict[str, Any] | None]] = {}
    skipped = session.scalars(
        select(m.ResearchCandidate)
        .where(m.ResearchCandidate.run_id == run.id, m.ResearchCandidate.drop_reason.like("already saved%"))
        .order_by(m.ResearchCandidate.id)
    )
    for cand in skipped:
        if not cand.domain:
            continue
        company = session.scalar(
            select(m.CompanyFound)
            .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .where(m.CompanyFound.domain == cand.domain, m.CompanyFound.run_id != run.id,
                   m.ResearchResult.status != Status.DUPLICATE)
            .order_by(m.CompanyFound.id).limit(1)
        )
        if company is not None:
            found.setdefault(company.id, (company, "website", {"website": cand.url}))
    duplicates = session.execute(
        select(m.DuplicateMatch, m.CompanyFound)
        .join(m.CompanyFound, m.CompanyFound.id == m.DuplicateMatch.company_id)
        .where(m.CompanyFound.run_id == run.id).order_by(m.DuplicateMatch.id)
    )
    for match, dup in duplicates:
        other = session.get(m.CompanyFound, match.matched_company_id)
        if other is not None and other.run_id != run.id:  # a duplicate of something in this same run is not "known"
            found.setdefault(other.id, (other, match.matched_on, {"name": dup.name, "website": dup.domain}))
    return found


def for_run(session: Session, run: m.ResearchRun) -> list[dict[str, Any]]:
    """The organisations this run found that were already saved by an earlier run, oldest record first."""
    earlier = _earlier(session, run)
    if not earlier:
        return []
    ids = sorted(earlier)
    results = {r.company_id: r for r in session.scalars(select(m.ResearchResult).where(m.ResearchResult.company_id.in_(ids)))}
    runs = {r.id: r for r in session.scalars(select(m.ResearchRun).where(m.ResearchRun.id.in_({earlier[i][0].run_id for i in ids})))}
    passes = _passes(session, ids)
    out = []
    for company_id in ids:
        company, matched_on, found_as = earlier[company_id]
        result = results.get(company_id)
        how, at = passes.get(company_id, (None, None))
        if how == "sent":
            state, tail = "sent", f"sent to the Outreach Agent on {ist_stamp(at)}"
        elif how == "pending_delivery":
            state, tail = "queued", "queued for the Outreach Agent"
        elif result is not None and result.review_status == review.REJECTED:
            state, tail = "rejected", "rejected by you"
        elif result is not None and review.blocker(session, company, result) is None:
            state, tail = "waiting", "waiting for your approval"
        else:
            state, tail = "unverified", "saved as Unverified"
        email, phone = review.contacts(session, company)
        evidence = (company.extra or {}) if company.source == "web" else {}
        fields = evidence.get("fields") or {}
        contacts = evidence.get("contacts") or {}
        out.append({
            "company_id": company_id,
            "name": company.name,
            "run_id": company.run_id,
            "run_query": (runs[company.run_id].query or {}) if company.run_id in runs else {},
            "state": state,
            "label": f"Known from run {company.run_id} · {tail}",
            "matched_on": matched_on,
            "found_as": found_as,
            "website": (fields.get("website") or {}).get("value") or company.domain,
            "address": (fields.get("address") or {}).get("value"),
            "email": email,
            "phone": phone,
            "emails": [_contact(h) | {"kind": h.get("kind")} for h in contacts.get("emails", [])],
            "phones": [_contact(h) for h in contacts.get("phones", [])],
            "evidence": {k: {"status": (fields.get(k) or {}).get("status"), "source_url": (fields.get(k) or {}).get("source_url"),
                             "snippet": ((fields.get(k) or {}).get("snippet") or "")[:300]}
                         for k in ("business_type", "company_name", "location") if fields.get(k)},
            "sent_at": at.isoformat(timespec="seconds") + "Z" if state == "sent" and at else None,
        })
    return out


def summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts for the chat: how many, which runs, how many already went to the Outreach Agent."""
    runs = sorted({i["run_id"] for i in items})
    return {
        "count": len(items), "runs": runs,
        "sent": sum(1 for i in items if i["state"] == "sent"),
        "waiting": sum(1 for i in items if i["state"] == "waiting"),
    }


def listing(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The rows of the chat's list: name, where it is known from, and the contacts saved for it."""
    return [{"name": i["name"], "tag": i["label"],
             "detail": " · ".join(x for x in (i.get("phone"), i.get("email"), i.get("address")) if x) or "no public contact saved"}
            for i in items]
