"""Passing a prospect to the existing Handoff Agent (sales) or WhatsApp Agent, through the shared agent kit.

The kit checks the connection against shared/flow/agent_flow.json, logs it and publishes it on Redis. The
Handoff Agent assigns the lead and alerts the sales team; this module only reports what that agent says.
"""

import logging
from typing import Any

from cargoflow_shared.agent_kit import AgentKit
from cargoflow_shared.flow import RouteNotAllowed
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import models as m
from app.adapters.handoff import HandoffClient
from app.models import Qualification as Q
from app.services.common import approval_blockers, log, normalize_phone

log_ = logging.getLogger(__name__)
TARGETS = ("handoff", "whatsapp")
# Kit handoff_log status -> what this agent shows.
KIT_STATUS = {
    "sent": "sent",
    "pending_delivery": "queued",
    "pending_approval": "awaiting_approval",
    "rejected": "failed",
}
# Handoff Agent assignment status -> what this agent shows. "accepted" means a salesperson picked it up.
ASSIGNMENT_STATUS = {"assigned": "assigned", "picked_up": "accepted", "escalated": "escalated"}


def lead_id(prospect: m.Prospect) -> str:
    return f"outreach-{prospect.id}"


def summary(prospect: m.Prospect) -> dict[str, Any]:
    """The qualification summary: only stored facts and the prospect's own words."""
    last = prospect.responses[-1] if prospect.responses else None
    emails = [
        {
            "kind": e.kind,
            "subject": e.subject,
            "status": e.status,
            "sent_at": e.sent_at.isoformat() if e.sent_at else None,
        }
        for e in prospect.emails
        if e.sent_at
    ]
    return {
        # Field names the Handoff Agent's LeadIn reads.
        "company": prospect.company_name,
        "contact": {
            "name": prospect.contact_name,
            "role": prospect.contact_role,
            "phone": prospect.phone,
            "email": prospect.email,
        },
        "city": prospect.location,
        "pains": [last.text[:500]] if last else [],
        "next_step": "Prospect replied with interest to outreach email; contact them.",
        # Outreach context for the salesperson.
        "sector": prospect.sector,
        "website": prospect.website,
        "research_summary": prospect.research_summary,
        "customer_response": last.text if last else None,
        "response_received_at": last.received_at.isoformat() if last else None,
        "classification_reason": last.reason if last else None,
        "emails": emails,
        "lead_source": prospect.lead_source,
    }


def whatsapp_blockers(prospect: m.Prospect) -> list[str]:
    reasons = []
    if not prospect.whatsapp_permission:
        reasons.append("no explicit WhatsApp permission recorded")
    if normalize_phone(prospect.phone) is None:
        reasons.append("no valid phone number")
    if prospect.response_status in (
        m.ResponseStatus.UNSUBSCRIBED,
        m.ResponseStatus.NOT_INTERESTED,
        m.ResponseStatus.UPSET,
    ):
        reasons.append("suppressed: no automatic messages")
    return reasons


def queue(
    session: Session,
    prospect: m.Prospect,
    target: str,
    actor: str,
    trigger: str | None = None,
    requested_by: str | None = None,
) -> m.Handoff:
    """Creates (or re-arms a failed) handoff row. Delivery happens in deliver_pending, outside this transaction.
    `requested_by` marks a person's routing choice (a tab or the chat)."""
    row = session.scalar(
        select(m.Handoff).where(m.Handoff.prospect_id == prospect.id, m.Handoff.target == target)
    )
    if row is not None and row.status not in ("failed", "blocked", "cancelled"):
        if requested_by:
            row.requested_by = requested_by[:64]
            _cancel_other(prospect, target)
        return row
    # A lead nobody has approved yet is not routed to anyone: not to the WhatsApp Agent, not to a salesperson.
    blockers = approval_blockers(prospect) + (whatsapp_blockers(prospect) if target == "whatsapp" else [])
    if row is None:
        row = m.Handoff(prospect_id=prospect.id, target=target)
        session.add(row)
        prospect.handoffs.append(row)
    row.trigger = trigger if target == "handoff" else None
    if requested_by:
        row.requested_by = requested_by[:64]
        _cancel_other(prospect, target)
    row.summary = summary(prospect)
    if blockers:
        row.status, row.detail = "blocked", "; ".join(blockers)
    else:
        row.status, row.detail = "pending", None
    log(
        session,
        prospect,
        actor,
        f"handoff.{row.status}",
        target=target,
        trigger=row.trigger,
        detail=row.detail,
    )
    return row


def phone_data(prospect: m.Prospect) -> dict[str, Any]:
    """The number of a lead that has no email, as plain data for the WhatsApp Agent. Consent is "none": passing a number
    on is not permission to message it, and the WhatsApp Agent sends nothing to a number without a yes."""
    return {
        "phone": prospect.phone, "name": prospect.company_name, "company": prospect.company_name,
        "campaign": prospect.run_title or "Research Agent",
        "context": prospect.research_summary or f"Phone-only lead from Research: {prospect.company_name}.",
        "opted_in": False, "consent_status": "none", "data_only": True,
        "sector": prospect.sector, "city": prospect.location, "website": prospect.website,
        "research_run_id": prospect.research_run_id, "lead_source": prospect.lead_source,
    }


def queue_phone_data(session: Session, prospect: m.Prospect, actor: str) -> m.Handoff | None:
    """A lead the Research Agent found with a phone and no email: its number is passed to the WhatsApp Agent as data, with
    consent "none". Only once a person has approved it, only once, and never as a message: the number of a person who
    has not said yes is stored there, not contacted. Returns None when there is nothing to pass."""
    if prospect.email or normalize_phone(prospect.phone) is None or approval_blockers(prospect):
        return None
    if prospect.response_status in (m.ResponseStatus.UNSUBSCRIBED, m.ResponseStatus.NOT_INTERESTED, m.ResponseStatus.UPSET):
        return None
    row = session.scalar(select(m.Handoff).where(m.Handoff.prospect_id == prospect.id, m.Handoff.target == "whatsapp"))
    if row is not None:
        return row
    row = m.Handoff(prospect_id=prospect.id, target="whatsapp", status="pending", summary=phone_data(prospect),
                    detail="Number passed as data only: consent none, no WhatsApp message is created.")
    session.add(row)
    prospect.handoffs.append(row)
    log(session, prospect, actor, "handoff.pending", target="whatsapp", data_only=True, consent_status="none")
    return row


def _cancel_other(prospect: m.Prospect, target: str) -> None:
    """A person's routing choice puts the lead in one tab only: the other target's undelivered row is cancelled."""
    for other in prospect.handoffs:
        if other.target != target and other.status in ("pending", "blocked", "failed"):
            other.status, other.detail = "cancelled", f"routed to {target} by a person"


async def deliver_pending(kit: AgentKit, engine: Engine) -> int:
    with Session(engine) as session:
        ids = list(session.scalars(select(m.Handoff.id).where(m.Handoff.status == "pending")))
    for handoff_id in ids:
        await deliver(kit, engine, handoff_id)
    return len(ids)


async def deliver(kit: AgentKit, engine: Engine, handoff_id: int) -> str:
    with Session(engine) as session:
        row = session.get_one(m.Handoff, handoff_id)
        if row.status != "pending":
            return row.status
        prospect = session.get_one(m.Prospect, row.prospect_id)
        args = {
            "lead_id": lead_id(prospect),
            "to": row.target,
            "payload": row.summary,
            "reason": f"Outreach: prospect {prospect.response_status} ({prospect.company_name})",
            "trigger": row.trigger if row.target == "handoff" else None,
            "actor": "outreach_agent",
        }
    try:
        view = await kit.pass_lead(**args)
        status, detail, kit_id = KIT_STATUS.get(view["status"], view["status"]), None, view["id"]
    except RouteNotAllowed as exc:
        status, detail, kit_id = "failed", str(exc)[:255], None
    except Exception as exc:  # noqa: BLE001 - recorded on the row and retried by a person
        log_.exception("handoff delivery failed", extra={"handoff_id": handoff_id})
        status, detail, kit_id = "failed", f"delivery error: {type(exc).__name__}", None
    with Session(engine) as session:
        row = session.get_one(m.Handoff, handoff_id)
        prospect = session.get_one(m.Prospect, row.prospect_id)
        row.status, row.detail, row.kit_handoff_id = status, detail, kit_id
        if row.target == "handoff":
            prospect.qualification_status = Q.HANDOFF_FAILED if status == "failed" else Q.HANDED_OFF
        log(session, prospect, "outreach_agent", f"handoff.{status}", target=row.target, detail=detail)
        session.commit()
    return status


async def refresh(kit: AgentKit, engine: Engine, client: HandoffClient | None) -> int:
    """Updates handoff rows from the kit log and from the Handoff Agent's own assignments. Read-only on both."""
    changed = 0
    with Session(engine) as session:
        rows = list(
            session.scalars(
                select(m.Handoff).where(
                    m.Handoff.status.in_(("queued", "awaiting_approval", "sent", "assigned"))
                )
            )
        )
        if not rows:
            return 0
        kit_ids = [r.kit_handoff_id for r in rows if r.kit_handoff_id]
        kit_rows = (
            {
                r.id: r.status
                for r in session.scalars(select(kit.m.HandoffLog).where(kit.m.HandoffLog.id.in_(kit_ids)))
            }
            if kit_ids
            else {}
        )
        assignments: dict[str, dict[str, Any]] = {}
        if client is not None and any(r.target == "handoff" for r in rows):
            try:
                assignments = await client.assignments()
            except Exception:  # noqa: BLE001 - unknown stays unknown; never guessed
                log_.info("handoff agent not reachable; assignment status unchanged")
        for row in rows:
            new = row.status
            if row.status in ("queued", "awaiting_approval") and row.kit_handoff_id in kit_rows:
                new = KIT_STATUS.get(kit_rows[row.kit_handoff_id], row.status)
            if row.target == "handoff" and (a := assignments.get(f"outreach-{row.prospect_id}")):
                new = ASSIGNMENT_STATUS.get(a.get("status", ""), new)
                row.detail = f"team {a.get('team')}" + (f", owner {a['owner']}" if a.get("owner") else "")
            if new != row.status:
                prospect = session.get_one(m.Prospect, row.prospect_id)
                log(
                    session, prospect, "handoff_agent", f"handoff.{new}", target=row.target, before=row.status
                )
                row.status = new
                changed += 1
        session.commit()
    return changed


def retry(session: Session, handoff_id: int, actor: str) -> m.Handoff:
    from app.services.common import Conflict, NotFound

    row = session.get(m.Handoff, handoff_id)
    if row is None:
        raise NotFound("Handoff not found")
    if row.status not in ("failed", "blocked"):
        raise Conflict(f"This handoff is {row.status}; only a failed or blocked one can be retried")
    prospect = session.get_one(m.Prospect, row.prospect_id)
    return queue(session, prospect, row.target, actor, trigger=row.trigger)
