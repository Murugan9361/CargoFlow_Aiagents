"""Submissions: the Verified rows the Research Agent sends here to be approved, one submission per Research run.

A submission is not an approval. Each lead of it is stored `pending_approval`; nothing is drafted, scheduled, routed
or sent for it until a person approves it here. Approving and rejecting need a signed-in person (the gateway sets the
`x-user` header; the router refuses a call without it), record who and when on each lead and in the activity log, and
touch only leads that are still pending. After an approval the caller starts drafting for exactly the leads approved.
Emails are still only sent after a person approves each draft (the existing flow).
"""

from typing import Any

from cargoflow_shared.db import utcnow
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models as m
from app.models import ApprovalStatus as A
from app.services import emails, pipeline
from app.services.common import NotFound, log, normalize_phone, valid_email
from app.services.pipeline import iso_z
from app.services.runner import Runner

AWAITING, PARTLY, APPROVED, REJECTED = "awaiting_approval", "partly_approved", "approved", "rejected"
SENT = (m.EmailStatus.SMTP_ACCEPTED, m.EmailStatus.DELIVERY_CONFIRMED)


def run_leads(session: Session, run_id: int | None = None, lock: bool = False) -> list[m.Prospect]:
    """The leads that arrived as a submission (they carry who submitted them), of one run or of every run."""
    query = (
        select(m.Prospect)
        .where(m.Prospect.submitted_by.is_not(None), m.Prospect.research_run_id.is_not(None))
        .options(selectinload(m.Prospect.emails))
        .order_by(m.Prospect.id)
    )
    if run_id is not None:
        query = query.where(m.Prospect.research_run_id == run_id)
    if lock:
        query = query.with_for_update()
    return list(session.scalars(query))


# ---- evidence ------------------------------------------------------------------------------------------------------


def _source(evidence: Any) -> dict[str, Any] | None:
    """{"url", "fetched_at"} from one piece of Research evidence (a source, or what an email or phone was read from)."""
    if not isinstance(evidence, dict):
        return None
    url = evidence.get("source_url") or evidence.get("url")
    if not isinstance(url, str) or not url:
        return None
    fetched = evidence.get("fetched_at")
    return {"url": url, "fetched_at": fetched if isinstance(fetched, str) and fetched else None}


def evidence_of(p: m.Prospect) -> list[dict[str, Any]]:
    """Every page the lead's contacts were read from, once each: its sources, then the page of each email and phone."""
    proof = ((p.research_origin or {}).get("evidence")) or {}
    found: dict[str, dict[str, Any]] = {}
    candidates = [*(proof.get("sources") or []), *(e.get("evidence") for e in proof.get("emails") or [] if isinstance(e, dict)),
                  *(x.get("evidence") for x in proof.get("phones") or [] if isinstance(x, dict))]  # fmt: skip
    for candidate in candidates:
        if (src := _source(candidate)) is None:
            continue
        have = found.setdefault(src["url"], src)
        have["fetched_at"] = have["fetched_at"] or src["fetched_at"]
    return list(found.values())


def email_source(p: m.Prospect) -> dict[str, Any] | None:
    proof = ((p.research_origin or {}).get("evidence")) or {}
    for entry in proof.get("emails") or []:
        if isinstance(entry, dict) and p.email and str(entry.get("value") or "").strip().lower() == p.email:
            return _source(entry.get("evidence"))
    return None


def phone_source(p: m.Prospect) -> dict[str, Any] | None:
    proof = ((p.research_origin or {}).get("evidence")) or {}
    mine = normalize_phone(p.phone)
    for entry in proof.get("phones") or []:
        if isinstance(entry, dict) and mine and normalize_phone(str(entry.get("value") or "")) == mine:
            return _source(entry.get("evidence"))
    return None


# ---- the shapes the page reads -----------------------------------------------------------------------------------------


def _initial(p: m.Prospect) -> m.Email | None:
    return emails.initial_email(p)


def draft_status(p: m.Prospect) -> str:
    email = _initial(p)
    if email is None:
        return "none"
    return "sent" if email.status in SENT else str(email.status)


def lead_view(p: m.Prospect) -> dict[str, Any]:
    return {
        "id": p.id,
        "company_name": p.company_name,
        "email": p.email,
        "phone": p.phone,
        "website": p.website,
        "approval_status": p.approval_status,
        "evidence": evidence_of(p),
        "email_source": email_source(p),
        "phone_source": phone_source(p),
        "intake_status": p.intake_status,
        "draft_status": draft_status(p),
    }


def state_of(awaiting: int, approved: int) -> str:
    if awaiting:
        return PARTLY if approved else AWAITING
    return APPROVED if approved else REJECTED


def drafting_of(runner: Runner, leads: list[m.Prospect]) -> dict[str, Any]:
    """Drafting for the approved leads of the run, counted from the database so it survives a restart: total = approved
    leads that can be emailed, written = those that have their initial email, needs_review = drafts that fail a check."""
    approved = [p for p in leads if p.approval_status == A.APPROVED and p.intake_status == m.IntakeStatus.VALID]
    drafted = [(p, e) for p in approved if (e := _initial(p)) is not None]
    total, written = len(approved), len(drafted)
    needs_review = sum(1 for _, e in drafted if pipeline.draft_row(e)["status"] == "needs_review")
    running = runner.draft_job.get("state") == "running"
    if not total:
        state = "idle"
    elif written >= total:
        state = "done"
    else:
        state = "running" if running else "done"
    return {"state": state, "total": total, "written": written, "needs_review": needs_review,
            "skipped": total - written if state == "done" else 0}  # fmt: skip


def _first(leads: list[m.Prospect], key: str) -> Any:
    for p in leads:
        proof = p.research_origin or {}
        if value := (proof.get(key) or (p.raw_research or {}).get(key)):
            return value
    return None


def submission_view(runner: Runner, run_id: int, leads: list[m.Prospect]) -> dict[str, Any]:
    awaiting = sum(1 for p in leads if p.approval_status == A.PENDING)
    approved = sum(1 for p in leads if p.approval_status == A.APPROVED)
    rejected = sum(1 for p in leads if p.approval_status == A.REJECTED)
    decided = [p for p in leads if p.approval_status == A.APPROVED and p.approved_at is not None]
    last = max(decided, key=lambda p: (p.approved_at, p.id)) if decided else None
    submitted = [p.submitted_at for p in leads if p.submitted_at]
    return {
        "run_id": run_id,
        "title": next((p.run_title for p in leads if p.run_title), None) or f"Research run {run_id}",
        "organisation_type": _first(leads, "organisation_type"),
        "place": _first(leads, "place") or _first(leads, "city"),
        "submitted_by": next((p.submitted_by for p in leads if p.submitted_by), ""),
        "submitted_at": iso_z(min(submitted)) if submitted else None,
        "total": len(leads),
        "awaiting": awaiting,
        "approved": approved,
        "rejected": rejected,
        "with_email": sum(1 for p in leads if valid_email(p.email)),
        "phone_only": sum(1 for p in leads if not valid_email(p.email) and p.phone),
        "state": state_of(awaiting, approved),
        "approved_by": last.approved_by if last else None,
        "approved_at": iso_z(last.approved_at) if last else None,
        "drafting": drafting_of(runner, leads),
        "leads": [lead_view(p) for p in leads],
    }


def list_all(session: Session, runner: Runner) -> dict[str, Any]:
    runs: dict[int, list[m.Prospect]] = {}
    for p in run_leads(session):
        runs.setdefault(int(p.research_run_id or 0), []).append(p)
    views = [submission_view(runner, run_id, leads) for run_id, leads in runs.items()]
    views.sort(key=lambda v: (v["submitted_at"] or "", v["run_id"]), reverse=True)
    return {"submissions": views}


def one(session: Session, runner: Runner, run_id: int) -> dict[str, Any]:
    leads = run_leads(session, run_id)
    if not leads:
        raise NotFound("No submission for this Research run")
    return submission_view(runner, run_id, leads)


def progress(session: Session, runner: Runner, run_id: int) -> tuple[str, dict[str, Any]]:
    """(state, drafting) of a run, for the answer to an approval or a rejection."""
    leads = run_leads(session, run_id)
    awaiting = sum(1 for p in leads if p.approval_status == A.PENDING)
    approved = sum(1 for p in leads if p.approval_status == A.APPROVED)
    return state_of(awaiting, approved), drafting_of(runner, leads)


# ---- decisions -----------------------------------------------------------------------------------------------------------


def why_not_approvable(p: m.Prospect) -> str | None:
    """A reason this lead cannot be approved as it stands (it would never become an email), else None."""
    if not p.email:
        return "no email (phone only)" if p.phone else "no email"
    if not valid_email(p.email):
        return "email invalid"
    if p.intake_status == m.IntakeStatus.DUPLICATE:
        return f"duplicate of lead #{p.duplicate_of_id}"
    if p.intake_status != m.IntakeStatus.VALID:
        return f"intake status is {p.intake_status}"
    return None


def _wanted(leads: list[m.Prospect], lead_ids: list[int] | None) -> list[int]:
    return list(dict.fromkeys(lead_ids)) if lead_ids else [p.id for p in leads]


def approve(runner: Runner, run_id: int, approver: str, lead_ids: list[int] | None = None,
            via: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Records the approval of the run's pending leads (all of them, or the chosen ones). Only pending leads change;
    the others come back in `skipped` with the reason. Drafting is started by the caller for `approved`."""
    approver = approver.strip()[:100]
    with Session(runner.engine) as session:
        leads = run_leads(session, run_id, lock=True)
        if not leads:
            raise NotFound("No submission for this Research run")
        by_id = {p.id: p for p in leads}
        now = utcnow()
        approved: list[int] = []
        skipped: list[dict[str, Any]] = []
        already = 0
        for lead_id in _wanted(leads, lead_ids):
            p = by_id.get(lead_id)
            if p is None:
                skipped.append({"id": lead_id, "why": "not part of this run"})
            elif p.approval_status == A.APPROVED:
                already += 1
                skipped.append({"id": lead_id, "why": "already approved"})
            elif p.approval_status == A.REJECTED:
                skipped.append({"id": lead_id, "why": "was rejected"})
            elif why := why_not_approvable(p):
                skipped.append({"id": lead_id, "why": why})
            else:
                p.approval_status, p.approved_by, p.approved_at = A.APPROVED, approver, now
                detail = {"run_id": run_id, "approved_by": approver} | ({"via": via} if via else {})
                log(session, p, approver[:64], "submission.approved", **detail)
                approved.append(lead_id)
        if approved:
            log(session, None, approver[:64], "submission.run_approved", run_id=run_id, by=approver,
                approved=len(approved), skipped=len(skipped), title=next((p.run_title for p in leads if p.run_title), None))  # fmt: skip
        session.commit()
        decided = [p for p in leads if p.approval_status == A.APPROVED and p.approved_at is not None]
        last = max(decided, key=lambda p: (p.approved_at, p.id)) if decided else None
        return {
            "run_id": run_id,
            "approved": approved,
            "skipped": skipped,
            "already": already,
            "approved_by": approver if approved else (last.approved_by if last else None),
            "approved_at": iso_z(now) if approved else (iso_z(last.approved_at) if last else None),
        }


def reject(runner: Runner, run_id: int, rejector: str, lead_ids: list[int] | None = None, reason: str | None = None,
           via: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Marks the run's pending leads rejected: they are never drafted. An approved or rejected lead is left as it is."""
    rejector = rejector.strip()[:100]
    with Session(runner.engine) as session:
        leads = run_leads(session, run_id, lock=True)
        if not leads:
            raise NotFound("No submission for this Research run")
        by_id = {p.id: p for p in leads}
        rejected: list[int] = []
        skipped: list[dict[str, Any]] = []
        for lead_id in _wanted(leads, lead_ids):
            p = by_id.get(lead_id)
            if p is None:
                skipped.append({"id": lead_id, "why": "not part of this run"})
            elif p.approval_status == A.APPROVED:
                skipped.append({"id": lead_id, "why": "already approved"})
            elif p.approval_status == A.REJECTED:
                skipped.append({"id": lead_id, "why": "was rejected"})
            else:
                p.approval_status = A.REJECTED
                detail = {"run_id": run_id, "rejected_by": rejector, "reason": reason} | ({"via": via} if via else {})
                log(session, p, rejector[:64], "submission.rejected", **detail)
                rejected.append(lead_id)
        if rejected:
            log(session, None, rejector[:64], "submission.run_rejected", run_id=run_id, by=rejector,
                rejected=len(rejected), reason=reason)  # fmt: skip
        session.commit()
        return {"run_id": run_id, "rejected": rejected, "skipped": skipped}
