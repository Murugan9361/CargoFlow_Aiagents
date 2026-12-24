"""The approval gate: a run collects and verifies, then waits for a person. Nothing is sent before that.

The state is stored on the run (`research_runs.flow_state`), so a page reload, a restart or opening the run
from Search History finds it exactly where it was:

    collecting -> awaiting_approval -> approved -> sending -> sent
                \\-> nothing_to_send       \\-> failed / cancelled

Only `sending` publishes events, and only for rows a person approved. There is no automatic approval.
"""

import logging
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import approvalmode
from app import models as m
from app.services import confidence, gate_text, review
from app.services.fit import Status

log = logging.getLogger(__name__)
GONE = ("sent", "pending_delivery")  # a pass to Outreach that is on its way or has arrived


COLLECTING, AWAITING, APPROVED, SENDING = "collecting", "awaiting_approval", "approved", "sending"
SENT, NOTHING, FAILED, CANCELLED = "sent", "nothing_to_send", "failed", "cancelled"
STATES = (COLLECTING, AWAITING, APPROVED, SENDING, SENT, NOTHING, FAILED, CANCELLED)
# A person may still approve in these states. The run is open, nothing has been sent.
OPEN = (AWAITING,)
# The send has been ordered and must be finished (also after a restart).
IN_FLIGHT = (APPROVED, SENDING)

LABELS = {
    COLLECTING: "Collecting",
    AWAITING: "Waiting for your approval",
    APPROVED: "Approved",
    SENDING: "Sending",
    SENT: "Sent to Outreach",
    NOTHING: "Nothing to send",
    FAILED: "Failed",
    CANCELLED: "Cancelled",
}


class GateError(Exception):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def _handoff_status(session: Session, company_ids: list[int]) -> dict[int, str]:
    """The newest non-rejected pass to Outreach for each company."""
    from app.kit import kit  # here: the kit imports this module's neighbours

    if not company_ids:
        return {}
    log = kit.m.HandoffLog
    wanted = {review.lead_id(i): i for i in company_ids}
    found: dict[int, str] = {}
    for lead, status in session.execute(
        select(log.lead_id, log.status)
        .where(log.lead_id.in_(wanted), log.to_target == "outreach", log.status != "rejected")
        .order_by(log.created_at)
    ):
        found[wanted[lead]] = status
    return found


def run_rows(session: Session, run_id: int) -> list[tuple[m.CompanyFound, m.ResearchResult]]:
    """The organisations of a run in the order the Review table shows them (row 1 is the first)."""
    return list(
        session.execute(
            select(m.CompanyFound, m.ResearchResult)
            .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .where(m.ResearchResult.run_id == run_id, m.ResearchResult.status != Status.DUPLICATE)
            .order_by(m.CompanyFound.id)
        )
    )


def numbered(session: Session, run_id: int) -> list[dict[str, Any]]:
    """Every row with its number, whether it may be approved, and why not."""
    rows = run_rows(session, run_id)
    sent = _handoff_status(session, [c.id for c, _ in rows])
    out = []
    for number, (company, result) in enumerate(rows, 1):
        why = review.blocker(session, company, result) if result.review_status != review.REJECTED else "Rejected."
        email, phone = review.contacts(session, company)
        out.append({
            "number": number, "id": company.id, "name": company.name, "email": email, "phone": phone,
            "approvable": why is None, "blocker": why, "decision": result.review_status,
            "handoff": sent.get(company.id), "batch": int((company.extra or {}).get("batch") or 1),
            "caution": confidence.caution(company.extra) if company.source == "web" and why is None else None,
        })
    return out


class CountsInconsistent(AssertionError):
    """Two numbers of one run disagree. The run fails loudly rather than show a number that cannot be true."""


def tally_rows(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Every count of a run, added up from the one list of rows `numbered` makes. The stage cards, the funnel, the batches,
    the table, the Outreach card and the chat all read these, so they cannot disagree.

    saved: rows kept for review. verified: rows that may be approved (the code rule). ready: verified and not yet
    sent. sent: passed to Outreach. with_contact: rows with an email or a phone read from their own website."""
    verified = [r for r in rows if r["approvable"]]
    return {
        "saved": len(rows),
        "verified": len(verified),
        "ready": sum(1 for r in verified if r["handoff"] not in GONE),
        "sent": sum(1 for r in rows if r["handoff"] == "sent"),
        "queued": sum(1 for r in rows if r["handoff"] == "pending_delivery"),
        "approved": sum(1 for r in rows if r["decision"] in review.SENDING_DECISIONS),
        "with_contact": sum(1 for r in rows if r["email"] or r["phone"]),
    }


def tally(session: Session, run_id: int) -> dict[str, int]:
    return tally_rows(numbered(session, run_id))


def assert_consistent(t: dict[str, int]) -> None:
    """Ready can never exceed Verified, Verified can never exceed what was saved, and nothing is ready when nothing is
    verified: "100 ready" next to "0 verified" is impossible."""
    if t["ready"] > t["verified"] or t["verified"] > t["saved"] or (t["verified"] == 0 and t["ready"] > 0):
        raise CountsInconsistent(
            f"{t['ready']} ready, {t['verified']} verified, {t['saved']} saved: ready cannot exceed verified, "
            "and verified cannot exceed saved.")


def batches(session: Session, run: m.ResearchRun, rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The batches a large request is collected in. A batch is complete once it is full or the search has ended;
    a complete batch can be approved on its own, while later ones are still being collected."""
    info = (run.report or {}).get("batches") or {}
    size, total = int(info.get("size") or 0), int(info.get("total") or 1)
    if not size or total < 2:
        return []
    rows = numbered(session, run.id) if rows is None else rows
    out = []
    for number in range(1, total + 1):
        mine = [r for r in rows if r["batch"] == number]
        complete = len(mine) >= size or run.status != "running"
        if not mine and run.status != "running":
            continue
        gone = GONE
        verified = sum(1 for r in mine if r["approvable"])
        ready_rows = sum(1 for r in mine if r["approvable"] and r["handoff"] not in gone)
        sent = sum(1 for r in mine if r["handoff"] in gone)
        # A batch need not be complete: once its rows have been verified and reviewed they can be approved while the search goes on.
        out.append({
            "number": number, "state": "complete" if complete else ("collecting" if mine or number == 1 or out and out[-1]["state"] == "complete" else "waiting"),
            "rows": len(mine), "size": size, "verified": verified, "ready": ready_rows, "sent": sent,
            "can_approve": ready_rows > 0,
            "why_not": None if ready_rows else (
                f"0 verified rows in this batch" if not verified else f"All {sent} verified rows in this batch were already sent"),
        })
    return out


def ready(session: Session, run_id: int) -> list[dict[str, Any]]:
    """Verified rows nobody has sent yet: what the bar offers. Approved but unsent rows count as ready."""
    return [r for r in numbered(session, run_id) if r["approvable"] and r["handoff"] not in ("sent", "pending_delivery")]


def contact_totals(session: Session, company_ids: list[int]) -> dict[str, int]:
    emails = phones = with_email = with_phone = 0
    for company_id in company_ids:
        company = session.get(m.CompanyFound, company_id)
        found = ((company.extra or {}).get("contacts") or {}) if company else {}
        e, p = review.contacts(session, company) if company else (None, None)
        emails += len(found.get("emails") or []) or (1 if e else 0)
        phones += len(found.get("phones") or []) or (1 if p else 0)
        with_email += 1 if e else 0
        with_phone += 1 if p else 0
    return {"emails": emails, "phones": phones, "with_email": with_email, "with_phone": with_phone}


def stored_state(session: Session, run: m.ResearchRun) -> str:
    """The stored state. Runs from before the gate existed have none: it is worked out from what they hold."""
    if run.flow_state:
        return run.flow_state
    if run.status == "running":
        return COLLECTING
    if run.status in ("failed",):
        return FAILED
    rows = numbered(session, run.id)
    if any(r["approvable"] and r["handoff"] not in ("sent", "pending_delivery") for r in rows):
        return AWAITING
    return SENT if any(r["handoff"] in ("sent", "pending_delivery") for r in rows) else NOTHING


def set_state(run: m.ResearchRun, state: str, note: str | None = None) -> None:
    assert state in STATES, state
    run.flow_state = state
    run.flow_note = note


def _saved_before(session: Session, run: m.ResearchRun) -> str | None:
    """Where the organisations this search skipped as "already saved" are now: which run, and whether they were
    sent or still wait for approval. None if the search skipped none."""
    domains = [d for d in session.scalars(
        select(m.ResearchCandidate.domain).where(
            m.ResearchCandidate.run_id == run.id, m.ResearchCandidate.drop_reason.like("already saved%")
        )
    ) if d]
    if not domains:
        return None
    n = len(domains)
    text = f"{n} matching organisation{'s were' if n != 1 else ' was'} already saved by an earlier search"
    earlier = session.execute(
        select(m.CompanyFound.id, m.CompanyFound.run_id)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.CompanyFound.domain.in_(domains), m.CompanyFound.run_id != run.id,
               m.ResearchResult.status != Status.DUPLICATE)
    ).all()
    if not earlier:
        return text + ", so none are new."
    runs = sorted({run_id for _, run_id in earlier})
    sent = sum(1 for status in _handoff_status(session, [i for i, _ in earlier]).values() if status in ("sent", "pending_delivery"))
    where = f" (run {runs[-1]})" if len(runs) == 1 else f" (runs {', '.join(str(r) for r in runs[-3:])})"
    text += f"{where}, so none are new."
    if sent >= len(earlier):
        return text + " They were already sent to the Outreach Agent."
    waiting = len(earlier) - sent
    return text + f" {sent} were sent to the Outreach Agent; {waiting} can still be reviewed in Search History."


def _nothing_reason(session: Session, run: m.ResearchRun) -> str:
    """One plain sentence for 'nothing to send', worked out from what the run recorded. It says "none has a public email
    or phone" only when that is true, and otherwise gives the real numbers."""
    from app.services import progress  # here: progress reads this module

    rows = numbered(session, run.id)
    before = _saved_before(session, run)
    if before and not rows:
        return f"{before} Try a wider area or another kind of organisation."
    if not rows:
        return "No organisation passed the checks. Try a wider area, another kind of organisation, or a different spelling."
    t, f = tally_rows(rows), progress.funnel(session, run)
    line = gate_text.contact_line(checked=f["confirmed"] + f["dropped_verify"], with_contact=t["with_contact"],
                                  verified=t["verified"], not_checked=f["dropped_discover"])
    if t["with_contact"] == 0:
        return f"{line} Try a wider area."
    if t["verified"] == 0:
        why = Counter((r["blocker"] or "").removeprefix("Cannot be approved: ") for r in rows if r["email"] or r["phone"])
        top = why.most_common(1)[0][0] if why else ""
        return f"{line} {top}".strip()
    return f"{line} Every verified row has already been decided."


def check_counts(session: Session, run: m.ResearchRun) -> None:
    """The run's own numbers must agree. If they do not the run fails loudly: it is marked failed with the reason, saved,
    logged as an error and raised, so nobody is asked to approve on numbers that cannot be true."""
    try:
        assert_consistent(tally(session, run.id))
    except CountsInconsistent as exc:
        run.status, run.alert = "failed", f"An internal check failed, so nothing can be approved from this run: {exc}"
        set_state(run, FAILED, run.alert)
        session.commit()
        log.error("run counts disagree", extra={"run_id": run.id}, exc_info=True)
        raise


def finish_collection(session: Session, run: m.ResearchRun) -> None:
    """Called when Verify and Review have finished: the run waits for a person, or says why nothing is waiting."""
    if run.flow_state == CANCELLED:
        return
    if run.status == "failed":
        set_state(run, FAILED, run.alert)
        return
    n = len(ready(session, run.id))
    if n:
        set_state(run, AWAITING, f"{n} ready to send to the Outreach Agent.")
    elif any(r["handoff"] in ("sent", "pending_delivery") for r in numbered(session, run.id)):
        # Batches approved while the search was still running: they were sent, and nothing else is waiting.
        set_state(run, SENT, "Sent to the Outreach Agent.")
    else:
        set_state(run, NOTHING, _nothing_reason(session, run))
    check_counts(session, run)


def finish_pass(session: Session, run: m.ResearchRun) -> None:
    """A second pass over the run has ended: the run waits for a person again, or says why nothing is waiting.
    Unlike the first collection, rows may already have been sent, and that stays true."""
    if run.flow_state == CANCELLED:
        return
    n = len(ready(session, run.id))
    if n:
        set_state(run, AWAITING, f"{n} ready to send to the Outreach Agent.")
    elif any(r["handoff"] in ("sent", "pending_delivery") for r in numbered(session, run.id)):
        set_state(run, SENT, "Sent to the Outreach Agent.")
    else:
        set_state(run, NOTHING, _nothing_reason(session, run))
    check_counts(session, run)


def settle(session: Session, run: m.ResearchRun) -> str:
    """Moves a run on when the facts say so: every approved lead published -> sent; nothing left to approve -> done.
    Called when the run is read, so the state is never stale."""
    state = stored_state(session, run)
    if state in IN_FLIGHT:
        approved = [r for r in numbered(session, run.id) if r["decision"] in review.SENDING_DECISIONS]
        if approved and all(r["handoff"] == "sent" for r in approved):
            left = len(ready(session, run.id))
            run.sent_at = run.sent_at or utcnow()
            set_state(run, AWAITING if left else SENT,
                      f"{left} still waiting for your approval." if left else f"Sent {len(approved)} to the Outreach Agent.")
            state = run.flow_state or state
    if state == NOTHING and run.flow_state == NOTHING and (n := len(ready(session, run.id))):
        # Closed as "nothing to send" under an older rule; the same stored evidence now has rows that may be approved.
        set_state(run, AWAITING, f"{n} ready to send to the Outreach Agent.")
        state = AWAITING
    if state == AWAITING and run.flow_state == AWAITING and not ready(session, run.id):
        # Everything that could be sent was decided one row at a time: nothing is waiting any more.
        sent = any(r["handoff"] in ("sent", "pending_delivery") for r in numbered(session, run.id))
        set_state(run, SENT if sent else NOTHING, "Every ready lead was decided." if not sent else "Sent to the Outreach Agent.")
        state = run.flow_state
    if run.flow_state is None and state != COLLECTING:
        run.flow_state = state
    return state


def view(session: Session, run: m.ResearchRun) -> dict[str, Any]:
    """What the left panel's Outreach card, bar and Review table need to know about the gate."""
    state = settle(session, run)
    rows = numbered(session, run.id)
    waiting = [r for r in rows if r["approvable"] and r["handoff"] not in ("sent", "pending_delivery")]
    sent = [r for r in rows if r["handoff"] == "sent"]
    queued = [r for r in rows if r["handoff"] == "pending_delivery"]
    totals = contact_totals(session, [r["id"] for r in waiting])
    return {
        "batches": batches(session, run, rows),
        "state": state,
        "label": LABELS[state],
        "note": run.flow_note,
        "ready": len(waiting),
        "ready_ids": [r["id"] for r in waiting],
        "with_email": sum(1 for r in waiting if r["email"]),
        "phone_only": sum(1 for r in waiting if not r["email"] and r["phone"]),
        "approval_where": approvalmode.where(),
        "emails": totals["emails"],
        "phones": totals["phones"],
        "sent": len(sent),
        "queued_unpublished": len(queued),
        "approved_by": run.approved_by,
        "approved_at": _iso(run.approved_at),
        "sent_at": _iso(run.sent_at),
        "open": state in OPEN and bool(waiting),
    }


def _iso(value: Any) -> str | None:
    """Columns hold naive UTC. The Z lets the browser show the time in IST."""
    return value.isoformat(timespec="seconds") + "Z" if value else None


def latest_run(session: Session, chat_session: str | None) -> m.ResearchRun | None:
    """The chat session's newest run: the one "approve" means."""
    if not chat_session:
        return None
    return session.scalar(
        select(m.ResearchRun).where(m.ResearchRun.session_id == chat_session).order_by(m.ResearchRun.id.desc()).limit(1)
    )
