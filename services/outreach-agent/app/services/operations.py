"""Every change the Outreach page can make, in one place. The tab routes and the chat tools both call these
functions, so a change made in a tab and the same change made in the chat run the same code and leave the
same audit entries. Each function commits its own work and returns plain data for the caller to show.
"""

import asyncio
import logging
from typing import Any

from cargoflow_shared.db import utcnow
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models as m
from app import schemas as s
from app.adapters import NotSent, OutgoingEmail, Rejected, Uncertain
from app.adapters.imap import MailboxError
from app.models import EmailStatus as E
from app.services import crm, emails, handoffs, inbox, intake, origin, pipeline, responses, sending, submissions
from app.services.common import (
    Conflict,
    NotEligible,
    NotFound,
    contact_blockers,
    email_hash,
    get_prospect,
    log,
    normalize_email,
    valid_email,
)
from app.services.runner import Runner

log_ = logging.getLogger(__name__)
WAITING = (E.DRAFT, E.PENDING_APPROVAL)
TARGETS = {"handoff": "Handoff Agent", "whatsapp": "WhatsApp Agent"}


# ---- leads --------------------------------------------------------------------------------------------


def research_inbox(session: Session, runner: Runner) -> dict[str, Any]:
    """What has arrived from the Research Agent, from real records only: leads by Research run, what is awaiting a
    person's approval, what was refused and why, and when the last event came."""
    leads = list(session.scalars(select(m.Prospect).order_by(m.Prospect.id)))
    genuine = [p for p in leads if origin.is_genuine(p.research_origin)]
    by_run: dict[int, int] = {}
    waiting: dict[int, int] = {}
    titles: dict[int, str] = {}
    for p in genuine:
        run = int(p.research_origin["run_id"])  # type: ignore[index]
        by_run[run] = by_run.get(run, 0) + 1
        if p.approval_status == m.ApprovalStatus.PENDING:
            waiting[run] = waiting.get(run, 0) + 1
        if p.run_title:
            titles.setdefault(run, p.run_title)
    # A submission waiting for a person is "awaiting approval", never "waiting for a draft".
    undrafted = [p for p in genuine if not p.emails and p.intake_status == m.IntakeStatus.VALID
                 and p.approval_status == m.ApprovalStatus.APPROVED]  # fmt: skip
    refused = list(
        session.scalars(select(m.Activity).where(m.Activity.action == "lead.rejected").order_by(m.Activity.id.desc()).limit(5))
    )
    last = max((p.created_at for p in genuine), default=None)
    return {
        "receiving": bool(runner.settings.redis_url),
        "last_event_at": last.isoformat() + "Z" if last else None,
        "leads": len(genuine),
        "by_run": [{"run_id": r, "leads": n, "awaiting": waiting.get(r, 0)} for r, n in sorted(by_run.items(), reverse=True)],
        "awaiting_approval": sum(waiting.values()),
        "submissions": [{"run_id": r, "leads": by_run[r], "awaiting": n, "title": titles.get(r) or f"Research run {r}"}
                        for r, n in sorted(waiting.items(), reverse=True)],  # fmt: skip
        "undrafted": len(undrafted),
        "refused": [{"reason": (a.detail or {}).get("reason"), "at": a.created_at.isoformat() + "Z"} for a in refused],
    }


def lead_detail(session: Session, lead_id: int) -> s.LeadDetail:
    p = session.scalar(
        select(m.Prospect)
        .where(m.Prospect.id == lead_id)
        .options(
            selectinload(m.Prospect.emails).selectinload(m.Email.events),
            selectinload(m.Prospect.responses),
            selectinload(m.Prospect.handoffs),
        )
    )
    if p is None:
        raise NotFound("Lead not found")
    activities = session.scalars(
        select(m.Activity).where(m.Activity.prospect_id == lead_id).order_by(m.Activity.id.desc()).limit(300)
    )
    detail = s.LeadDetail.model_validate(p)
    detail.activities = [s.ActivityOut.model_validate(a) for a in activities]
    detail.blockers = contact_blockers(session, p)
    detail.reengagement_blockers = contact_blockers(session, p, for_reengagement=True)
    detail.stage, detail.customer, detail.upset = pipeline.stage(p), pipeline.customer(p), pipeline.upset(p)
    detail.origin_line = origin.line(p.research_origin)
    if (detail.origin_line and p.approval_status == m.ApprovalStatus.APPROVED and p.approved_by and p.approved_at
            and not (p.research_origin or {}).get("approved_by")):  # a submission, approved here by a person
        detail.origin_line += f"; approved in Outreach by {p.approved_by} on {p.approved_at.day} {p.approved_at:%b}"
    detail.suppressed = bool(p.email) and email_hash(p.email) in pipeline._suppressed_since(session)
    return detail


async def fix_lead(runner: Runner, actor: str, lead_id: int, fields: dict[str, Any]) -> None:
    """Corrects an incomplete or failed record and checks it again. The original research data stays."""
    editable = ("company_name", "contact_name", "contact_role", "email", "phone", "website", "sector", "location")
    with Session(runner.engine) as session:
        p = get_prospect(session, lead_id, lock=True)
        if p.intake_status not in (m.IntakeStatus.INCOMPLETE, m.IntakeStatus.FAILED):
            raise Conflict(f"Only an incomplete or failed record can be corrected; this one is {p.intake_status}")
        changes = {k: v for k, v in fields.items() if k in editable}
        for key, value in changes.items():
            if key == "email":
                value = normalize_email(value)
            if key == "sector":
                p.sector, p.sector_source = intake.identify_sector(value)
                continue
            setattr(p, key, value)
        p.validation_errors = intake.validate(intake.ProspectIn(company_name=p.company_name, email=p.email,
                                                                 phone=p.phone))  # fmt: skip
        blocking = [x for x in p.validation_errors if "kept for review" not in x]
        if p.email and session.scalar(select(m.Prospect.id).where(m.Prospect.email == p.email, m.Prospect.id != p.id)):
            raise Conflict("Another lead already has this email address")
        p.intake_status = m.IntakeStatus.INCOMPLETE if blocking else m.IntakeStatus.VALID
        log(session, p, actor, "prospect.corrected", fields=sorted(changes), intake_status=p.intake_status)
        session.commit()


def set_eligibility(session: Session, actor: str, lead_id: int, changes: dict[str, Any]) -> None:
    p = get_prospect(session, lead_id, lock=True)
    for key, value in changes.items():
        setattr(p, key, value)
    log(session, p, actor, "prospect.eligibility_changed", **changes)
    session.commit()


def add_note(session: Session, actor: str, lead_id: int, text: str) -> None:
    p = get_prospect(session, lead_id)
    log(session, p, actor, "note.added", text=text)
    session.commit()


def record_reply(session: Session, actor: str, lead_id: int, body: s.ResponseIn) -> None:
    """A real reply the lead sent, pasted from the mailbox. The rules classify it unless the person chose."""
    responses.record(session, lead_id, body.text, source="manual", actor=actor, received_at=body.received_at,
                     classification=body.classification, follow_up_at=body.follow_up_at)  # fmt: skip
    session.commit()


def reclassify(session: Session, actor: str, response_id: int, classification: str, follow_up_at: Any) -> int:
    response = responses.reclassify(session, response_id, classification, actor, follow_up_at)
    session.commit()
    return response.prospect_id


def reactivate(session: Session, actor: str, lead_id: int, evidence: str) -> None:
    responses.reactivate(session, lead_id, evidence, actor)
    session.commit()


def resolve_email(session: Session, actor: str, email_id: int, action: str) -> int:
    email = sending.resolve(session, email_id, action, actor)
    session.commit()
    return email.prospect_id


def record_email_event(session: Session, actor: str, email_id: int, kind: str, source: str, evidence: str) -> int:
    """A verified delivery confirmation or bounce (e.g. from a DSN). A bounce suppresses the address."""
    email = emails.record_event(session, email_id, kind, source, evidence, actor)
    if kind == "bounced":
        p = email.prospect
        inbox.suppress(session, p.email, "hard_bounce", actor, evidence[:200], p)
        log(session, p, actor, "sequence.stopped", reason="bounce recorded")
    session.commit()
    return email.prospect_id


# ---- submissions --------------------------------------------------------------------------------------


async def approve_submission(runner: Runner, run_id: int, approver: str, lead_ids: list[int] | None,
                             via: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A signed-in person approves the pending leads of a Research run. The approval is recorded first (who, when,
    one activity per lead, one audit entry); then drafting starts for exactly the leads approved and nothing else.
    A running draft job never fails the approval: the leads are queued behind it, and the scheduler's
    process_pending is the safety net. Emails are still only sent after a person approves each draft."""
    result = await asyncio.to_thread(submissions.approve, runner, run_id, approver, lead_ids, via)
    if result["approved"]:
        try:
            start_drafts(runner, approver[:64], result["approved"], queue=True)
        except Exception:  # noqa: BLE001 - the approval stands; process_pending drafts these leads on the next tick
            log_.exception("drafting could not start after an approval", extra={"run_id": run_id})

    def progress() -> tuple[str, dict[str, Any]]:
        with Session(runner.engine) as session:
            return submissions.progress(session, runner, run_id)

    state, drafting = await asyncio.to_thread(progress)
    return {**result, "drafting": drafting, "state": state}


async def reject_submission(runner: Runner, run_id: int, rejector: str, lead_ids: list[int] | None,
                            reason: str | None, via: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A signed-in person rejects the pending leads of a Research run. They are never drafted."""
    result = await asyncio.to_thread(submissions.reject, runner, run_id, rejector, lead_ids, reason, via)

    def progress() -> str:
        with Session(runner.engine) as session:
            return submissions.progress(session, runner, run_id)[0]

    return {**result, "state": await asyncio.to_thread(progress)}


# ---- drafts -------------------------------------------------------------------------------------------


def start_drafts(runner: Runner, actor: str, lead_ids: list[int] | None, queue: bool = False) -> dict[str, Any]:
    """Starts writing one email per eligible lead (the model, or the template without a key). Poll draft_job.
    Only leads a person approved are written for. With `queue`, a running job is not an error: the leads are drafted
    right after it."""
    return runner.start_draft_all(lead_ids, actor, queue=queue)


async def draft_one(runner: Runner, actor: str, lead_id: int) -> None:
    with Session(runner.engine) as session:
        p = get_prospect(session, lead_id)
        if blockers := contact_blockers(session, p):
            raise NotEligible("Not eligible for an email: " + "; ".join(blockers))
        if emails.initial_email(p) is not None:
            raise Conflict("This lead already has its one initial email")
    await runner.draft(lead_id, actor=actor)


def edit_draft(session: Session, actor: str, email_id: int, subject: str, body: str) -> dict[str, Any]:
    email = crm.edit(session, email_id, subject, body, actor)
    session.commit()
    return pipeline.draft_row(email)


def approve_drafts(runner: Runner, actor: str, email_ids: list[int]) -> dict[str, Any]:
    """Queues each draft for the paced sender. A draft that fails the server check is refused with the reason."""
    approved, refused = [], []
    with Session(runner.engine) as session:
        for email_id in email_ids:
            try:
                email = crm.approve(session, email_id, actor, runner.settings)
                session.commit()
                approved.append(email.id)
            except (Conflict, NotEligible, NotFound, ValueError) as exc:
                session.rollback()
                refused.append({"email_id": email_id, "reason": str(exc)})
    return {"approved": approved, "refused": refused}


def reject_drafts(runner: Runner, actor: str, email_ids: list[int], reason: str | None) -> dict[str, Any]:
    rejected, refused = [], []
    with Session(runner.engine) as session:
        for email_id in email_ids:
            try:
                crm.reject(session, email_id, actor, reason)
                session.commit()
                rejected.append(email_id)
            except (Conflict, NotFound) as exc:
                session.rollback()
                refused.append({"email_id": email_id, "reason": str(exc)})
    return {"rejected": rejected, "refused": refused}


def batch_emails(session: Session, sector: str) -> list[m.Email]:
    if sector not in (*crm.SECTORS, "Other"):
        raise NotFound(f"Unknown sector; use one of: {', '.join((*crm.SECTORS, 'Other'))}")
    rows = session.scalars(select(m.Email).where(m.Email.kind == m.EmailKind.INITIAL).order_by(m.Email.id))
    return [e for e in rows if crm.sector_of(e.prospect) == sector]


def batch_waiting(session: Session, sector: str) -> list[m.Email]:
    return [e for e in batch_emails(session, sector) if e.status in WAITING]


def approve_batch(runner: Runner, actor: str, sector: str) -> dict[str, Any]:
    """Approves every waiting draft of the sector that passes the server check; the rest are listed."""
    with Session(runner.engine) as session:
        ids = [e.id for e in batch_waiting(session, sector)]
    if not ids:
        raise Conflict(f"The {sector} batch has no draft waiting for approval")
    result = approve_drafts(runner, actor, ids)
    with Session(runner.engine) as session:
        log(session, None, actor, "batch.approved", sector=sector, approved=len(result["approved"]),
            refused=len(result["refused"]))  # fmt: skip
        session.commit()
    return {"sector": sector, **result}


def reject_batch(runner: Runner, actor: str, sector: str, reason: str | None) -> dict[str, Any]:
    with Session(runner.engine) as session:
        ids = [e.id for e in batch_emails(session, sector) if e.status in (*WAITING, E.APPROVED)]
    if not ids:
        raise Conflict(f"The {sector} batch has no draft to reject")
    result = reject_drafts(runner, actor, ids, reason or f"{sector} batch rejected")
    with Session(runner.engine) as session:
        log(session, None, actor, "batch.rejected", sector=sector, rejected=len(result["rejected"]))
        session.commit()
    return {"sector": sector, **result}


# ---- sending ------------------------------------------------------------------------------------------


def set_paused(runner: Runner, actor: str, paused: bool) -> dict[str, Any]:
    """Pause stops the paced sender after the current email; resume (or start) lets approved emails go out."""
    with Session(runner.engine) as session:
        sending.set_paused(session, runner.settings, paused, actor)
        session.commit()
        return pipeline.send_queue(session, runner.settings)["settings"]


async def send_test(runner: Runner, actor: str, email_id: int | None) -> dict[str, Any]:
    """Sends one draft (or a short test text) to the configured test address only. Never to a lead."""
    settings = runner.settings
    to = normalize_email(settings.test_recipient or settings.smtp_from_email)
    if not valid_email(to):
        raise Conflict("No valid test address: set OUTREACH_TEST_RECIPIENT or SMTP_FROM_EMAIL")
    with Session(runner.engine) as session:
        if email_id is not None:
            email = crm.initial(session, email_id, lock=False)
            subject, text = f"[TEST] {email.subject}", email.body
        else:
            subject, text = "[TEST] CargoFlow outreach", "This is a test email from the CargoFlow Outreach Agent."
    outgoing = OutgoingEmail(to=to or "", subject=subject, text=text, sender=f"CargoFlow <{settings.smtp_from_email}>",
                             key=f"test-{utcnow().timestamp()}", reply_to=settings.reply_to)  # fmt: skip
    try:
        delivery = await asyncio.to_thread(runner.mailer.send, outgoing)
        result = {"ok": True, "to": to, "mode": settings.sending_mode, "message_id": delivery.message_id,
                  "message": f"Sent to {to}"}  # fmt: skip
    except (NotSent, Rejected, Uncertain) as exc:
        result = {"ok": False, "to": to, "mode": settings.sending_mode, "message_id": None, "message": str(exc)}
    with Session(runner.engine) as session:
        log(session, None, actor, "email.test_sent", to=to, ok=result["ok"], mode=settings.sending_mode,
            email_id=email_id)  # fmt: skip
        session.commit()
    return result


async def poll_mailbox(runner: Runner) -> dict[str, Any]:
    try:
        return await runner.poll_inbox()
    except MailboxError as exc:
        raise Conflict(str(exc)) from None


# ---- suppression and routing --------------------------------------------------------------------------


def suppress_emails(runner: Runner, actor: str, addresses: list[str], reason: str | None) -> dict[str, Any]:
    """Adds each address to the suppression list and stops every unsent email to it, for every agent."""
    added, invalid = 0, []
    with Session(runner.engine) as session:
        for address in addresses:
            e = normalize_email(address)
            if not valid_email(e):
                invalid.append(address)
                continue
            added += inbox.suppress(session, e, "manual", actor, reason)
        session.commit()
    return {"added": added, "already_listed": len(addresses) - added - len(invalid), "invalid": invalid}


def suppress_leads(runner: Runner, actor: str, lead_ids: list[int], reason: str | None) -> dict[str, Any]:
    with Session(runner.engine) as session:
        found = {p.id: p.email for p in session.scalars(select(m.Prospect).where(m.Prospect.id.in_(lead_ids)))}
    no_email = [i for i in lead_ids if not found.get(i)]
    result = suppress_emails(runner, actor, [e for e in found.values() if e], reason)
    return {**result, "no_email": no_email}


async def route_leads(runner: Runner, actor: str, lead_ids: list[int], target: str) -> dict[str, Any]:
    """A person's routing choice: hand the leads to the Handoff Agent (brief, salesperson, call within 15
    business minutes) or to the WhatsApp Agent (only with a number and consent; otherwise Email only)."""
    if target not in TARGETS:
        raise NotFound(f"Unknown target; use one of: {', '.join(TARGETS)}")
    routed, blocked, row_ids = [], [], []
    with Session(runner.engine) as session:
        for lead_id in lead_ids:
            p = get_prospect(session, lead_id, lock=True)
            row = handoffs.queue(session, p, target, actor, trigger="asks_person" if target == "handoff" else None,
                                 requested_by=actor)  # fmt: skip
            session.flush()
            if row.status == "blocked":
                blocked.append({"lead_id": lead_id, "reason": row.detail or "blocked"})
            else:
                routed.append(lead_id)
                row_ids.append(row.id)
        session.commit()
    if runner.kit is not None:
        for row_id in row_ids:
            await handoffs.deliver(runner.kit, runner.engine, row_id)
    return {"target": target, "routed": routed, "blocked": blocked}


async def retry_handoff(runner: Runner, actor: str, handoff_id: int) -> int:
    with Session(runner.engine) as session:
        row = handoffs.retry(session, handoff_id, actor)
        session.commit()
        lead_id = row.prospect_id
    if runner.kit is not None:
        await handoffs.deliver(runner.kit, runner.engine, handoff_id)
    return lead_id
