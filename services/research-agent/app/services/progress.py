"""What a run has done so far, worked out from the database each time. Every number comes from code."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services import confidence, review
from app.services.fit import Status

# The five stages of the flow, in order. The pipeline's own steps map onto stages 2 to 4.
STAGES = (
    ("query", "User query"),
    ("discover", "Discover"),
    ("verify", "Verify"),
    ("review", "Review"),
    ("outreach", "Outreach"),
)
_STAGE_OF = {"discover": 1, "websites": 2, "verify": 2, "dedupe": 3, "prepare": 3}
FINISHED = ("completed", "failed", "budget_stopped")
DEFAULT_COUNT = 10
EVENT_TYPES = (
    "run.started", "stage.started", "stage.progress", "row.added", "row.updated", "stage.done", "stage.failed",
    "run.finished",
)


def query_of(run: m.ResearchRun) -> dict[str, Any]:
    """What was asked for, in the words of the flow."""
    q = run.query or {}
    return {
        "organisation_type": q.get("what"),
        "place": q.get("area"),
        "city": q.get("city"),
        "count": q.get("limit") or DEFAULT_COUNT,
    }


def _live_states(run: m.ResearchRun) -> dict[str, str] | None:
    """Discover and Verify run side by side, so the run reports each one's own state (None for older runs)."""
    phase = (run.report or {}).get("phase")
    if not phase:
        return None
    d, v = phase.get("discover", "pending"), phase.get("verify", "pending")
    if run.status == "completed":
        return {"discover": "done", "verify": "done", "review": "done"}
    if run.status == "running":
        return {
            "discover": "running" if d == "running" else "done",
            "verify": {"running": "running", "done": "done"}.get(v, "pending"),
            "review": "running" if d != "running" and v == "done" else "pending",
        }
    # Stopped or failed: what was running is what failed.
    out = {"discover": "failed" if d == "running" else "done", "verify": "failed" if v == "running" else
           ("done" if v == "done" else "pending"), "review": "pending"}
    if d == "done" and v == "done":
        out["review"] = "failed"
    return out


def stages(run: m.ResearchRun, c: dict[str, int]) -> list[dict[str, Any]]:
    """Pending, running, done or failed for each stage, with that stage's own counts.
    The query is done as soon as the run exists. Outreach is running while approved leads are waiting to be
    sent, and done once every approved lead has been sent."""
    live = _live_states(run)
    at = _STAGE_OF.get(run.stage or "", 1)
    out = []
    for i, (key, name) in enumerate(STAGES):
        if key == "query":
            state = "done"
        elif key == "outreach":
            sent, approved = c.get("sent", 0), c.get("approved", 0)
            state = "done" if sent and sent >= approved else "running" if approved > sent else "pending"
        elif live is not None:
            state = live[key]
        elif run.status == "completed":
            state = "done"
        elif i < at:
            state = "done"
        elif i == at:
            state = "running" if run.status == "running" else "failed"
        else:
            state = "pending"
        out.append({"key": key, "name": name, "state": state, "counts": _stage_counts(key, run, c)})
    return out


def _stage_counts(key: str, run: m.ResearchRun, c: dict[str, int]) -> dict[str, int]:
    if key == "query":
        return {"requested": query_of(run)["count"]}
    if key == "discover":
        # The run's report lists every candidate as it is found; saved rows only exist after the last step.
        report = run.report or {}
        listed = len(report.get("found") or [])
        sources = report.get("sources") or []
        return {
            "found": max(listed, c.get("organisations", 0) + c.get("duplicates_removed", 0)),
            "seconds": int(report.get("elapsed_s") or 0),
            "sources_ok": sum(1 for x in sources if x["state"] == "answering"),
            "sources_total": len(sources),
        }
    if key == "verify":
        checked = sum(1 for f in (run.report or {}).get("found") or [] if f.get("outcome"))
        return {"checked": checked, "with_contact": c.get("with_contact", 0), "verified": c.get("verified", 0)}
    if key == "review":
        return {"duplicates_removed": c.get("duplicates_removed", 0), "ready": c.get("organisations", 0)}
    return {"approved": c.get("approved", 0), "sent": c.get("sent", 0)}


def counts(session: Session, run: m.ResearchRun) -> dict[str, int]:
    rows = session.execute(
        select(m.CompanyFound, m.ResearchResult)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.ResearchResult.run_id == run.id)
    ).all()
    kept = [(c, r) for c, r in rows if r.status != Status.DUPLICATE]
    with_contact = [c for c, _ in kept if any(review.contacts(session, c))]
    verified = [c for c, _ in kept if c.source == "web" and confidence.approvable(c.extra) is None]
    from app.kit import kit  # here, not at the top: the kit imports this module

    log = kit.m.HandoffLog
    ids = {review.lead_id(c.id) for c, _ in kept}
    sent = len(set(session.scalars(
        select(log.lead_id).where(log.lead_id.in_(ids), log.to_target == "outreach", log.status == "sent")
    ))) if ids else 0
    return {
        "sent": sent,
        "organisations": len(kept),
        "with_contact": len(with_contact),
        "verified": len(verified),
        "duplicates_removed": len(rows) - len(kept),
        "approved": sum(1 for _, r in kept if r.review_status == review.APPROVED),
    }


def summary(run: m.ResearchRun, c: dict[str, int]) -> str:
    """The chat's answer about a finished run. Written from the counts above, never by a model."""
    place = (run.query or {}).get("city") or "the area you asked for"
    if run.status != "completed":
        return f"The search did not finish. {run.alert or ''}".strip()
    if not c["organisations"]:
        return f"I found no organisations in {place}. {run.alert or 'Nothing was made up to fill the gap.'} Want me to try a wider area, another kind of organisation, or a different spelling?".strip()
    n = c["organisations"]
    noun = "organisation" if n == 1 else "organisations"
    seconds = int((run.report or {}).get("elapsed_s") or 0)
    took = f" in {seconds} s" if seconds else ""
    with_contact = c["verified"]
    none = n - with_contact
    text = f"Found {n} {noun} in {place}{took}. {with_contact} {'has' if with_contact == 1 else 'have'} a public email or phone."
    if none:
        text += f" {none} {'has' if none == 1 else 'have'} none, and I have not guessed any."
    return text + " Review and approve on the left."


def rows(session: Session, run: m.ResearchRun) -> list[dict[str, Any]]:
    """The organisations found so far, as the left panel's table needs them."""
    found = session.execute(
        select(m.CompanyFound, m.ResearchResult)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.ResearchResult.run_id == run.id, m.ResearchResult.status != Status.DUPLICATE)
        .order_by(m.CompanyFound.id)
    ).all()
    return [
        {
            "id": c.id,
            "name": c.name,
            "city": c.city,
            "verified": c.source == "web" and confidence.approvable(c.extra) is None,
            "review_status": r.review_status,
        }
        for c, r in found
    ]


def snapshot(session: Session, run: m.ResearchRun) -> dict[str, Any]:
    c = counts(session, run)
    return {
        "run_id": run.id,
        "session_id": run.session_id,
        "status": run.status,
        "stage": run.stage,
        "alert": run.alert,
        "query": query_of(run),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "stages": stages(run, c),
        "counts": c,
        "rows": rows(session, run),
        "finished": run.status in FINISHED,
        "summary": summary(run, c) if run.status in FINISHED else None,
    }


def diff(prev: dict[str, Any] | None, cur: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The typed events that take a client from `prev` (None: it has seen nothing) to `cur`.
    Computed from two database snapshots, so every event is true and a reconnecting client is simply
    replayed from nothing."""
    run_id = cur["run_id"]
    events: list[tuple[str, dict[str, Any]]] = []
    if prev is None:
        events.append(("run.started", {"run_id": run_id, "query": cur["query"], "started_at": cur["started_at"]}))
    old_stages = {s["key"]: s for s in prev["stages"]} if prev else {}
    for stage in cur["stages"]:
        key, old = stage["key"], old_stages.get(stage["key"], {"state": "pending", "counts": None})
        base = {"run_id": run_id, "stage": key}
        if stage["state"] != old["state"]:
            if old["state"] == "pending" and stage["state"] != "pending":
                events.append(("stage.started", base))
            if old["counts"] != stage["counts"] and stage["state"] != "pending" and prev is not None:
                events.append(("stage.progress", {**base, "counts": stage["counts"]}))
            if stage["state"] == "done":
                events.append(("stage.done", {**base, "counts": stage["counts"]}))
            elif stage["state"] == "failed":
                events.append(("stage.failed", {**base, "reason": cur["alert"] or "The stage did not finish."}))
        elif stage["state"] == "running" and old["counts"] != stage["counts"]:
            events.append(("stage.progress", {**base, "counts": stage["counts"]}))
    old_rows = {r["id"]: r for r in (prev["rows"] if prev else [])}
    for row in cur["rows"]:
        if row["id"] not in old_rows:
            events.append(("row.added", {"run_id": run_id, "row": row}))
        elif row != old_rows[row["id"]]:
            events.append(("row.updated", {"run_id": run_id, "row": row}))
    if cur["finished"] and not (prev and prev["finished"]):
        events.append(("run.finished", {"run_id": run_id, "status": cur["status"], "summary": cur["summary"],
                                        "counts": cur["counts"]}))  # fmt: skip
    return events
