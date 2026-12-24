"""What a run has done so far, worked out from the database each time. Every number comes from code."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import compliance, geo, sources
from app import models as m
from app.config import WebSettings
from app.services import confidence, gate, gate_text, review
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
DEFAULT_COUNT = WebSettings().default_count  # used only when the owner gave no number
EVENT_TYPES = (
    "run.started", "stage.started", "stage.progress", "row.added", "row.updated", "stage.done", "stage.failed",
    "run.finished", "gate.updated",
)


def query_of(run: m.ResearchRun) -> dict[str, Any]:
    """What was asked for, in the words of the flow. Each run carries its own request and its own title."""
    from app import workflow  # here: the workflow reads this module's neighbours

    q = run.query or {}
    return {
        "title": workflow.title_of(q),
        "organisation_type": q.get("what"),
        "place": q.get("area"),
        "city": q.get("city"),
        "country": q.get("country"),
        "country_name": geo.country_name(q.get("country")),
        "region": q.get("region"),
        "world": bool(q.get("world")),
        "ranking": q.get("ranking"),
        "require": q.get("require") or [],  # filters such as "contact": shown as tags, never part of the title
        "radius_km": q.get("radius_km") if q.get("centre") else None,
        "count": q.get("limit") or DEFAULT_COUNT,
        "count_defaulted": bool(q.get("count_defaulted")) or not q.get("limit"),
        "asked": q.get("asked"),  # what the owner asked for, when it was more than one run holds
        "local_terms": q.get("local_terms") or [],
        "language": q.get("language"),
        "corrected": q.get("corrected") or [],  # words the owner mistyped, shown with the title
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


def funnel(session: Session, run: m.ResearchRun) -> dict[str, Any]:
    """What became of every website the search offered, added up from research_candidates.
    discovered = dropped at discover + dropped at verify + dropped at review + saved (+ undecided while running)."""
    groups = session.execute(
        select(m.ResearchCandidate.stage, m.ResearchCandidate.status, m.ResearchCandidate.drop_reason, func.count())
        .where(m.ResearchCandidate.run_id == run.id)
        .group_by(m.ResearchCandidate.stage, m.ResearchCandidate.status, m.ResearchCandidate.drop_reason)
    ).all()
    total = sum(n for *_, n in groups)
    drops = [
        {"stage": stage, "reason": reason or "no reason recorded", "n": n}
        for stage, status, reason, n in sorted(groups, key=lambda g: -g[3]) if status == "dropped"
    ]
    at = lambda stage: sum(d["n"] for d in drops if d["stage"] == stage)  # noqa: E731
    saved = sum(n for _, status, _, n in groups if status == "saved")
    undecided = sum(n for _, status, _, n in groups if status == "found")
    confirmed = total - at("discover") - at("verify") - undecided
    checked = total - at("discover") - undecided
    # One line to read at a glance; the breakdown underneath is the same numbers, reason by reason.
    line = f"{total} found · {checked} checked · {confirmed} confirmed · {saved} saved"
    if undecided:
        line += f" · {undecided} still being checked"
    return {
        "discovered": total,
        "dropped_discover": at("discover"),
        "dropped_verify": at("verify"),
        "dropped_review": at("review"),
        "confirmed": confirmed,  # passed Verify
        "saved": saved,
        "undecided": undecided,
        "drops": drops,
        "summary": line,
        "breakdown": [
            {"stage": key, "label": label, "n": at(key), "reasons": [{"reason": d["reason"], "n": d["n"]} for d in drops if d["stage"] == key]}
            for key, label in (("discover", "Left out at Discover"), ("verify", "Dropped at Verify"), ("review", "Left out at Review"))
            if at(key)
        ],
    }


def _reasons(f: dict[str, Any], stage: str, n: int = 3) -> str:
    items = [d for d in f["drops"] if d["stage"] == stage][:n]
    return "; ".join(f"{d['n']} {d['reason']}" for d in items)


def _judge(key: str, f: dict[str, Any], run: m.ResearchRun, state: str) -> tuple[str, str | None, str | None]:
    """(state, tone, note). A stage with input and no output is amber with its top reasons; a stage with no input
    is skipped; a failed stage carries the run's message. Never a green Done for an empty result."""
    if state == "failed":
        return state, "red", run.alert or "The stage did not finish."
    if state != "done" or run.status not in FINISHED:
        return state, None, None
    if key == "discover":
        if f["discovered"] == 0:
            return state, "amber", "Done · nothing found. The search sources returned no websites."
        if f["discovered"] == f["dropped_discover"]:
            return state, "amber", f"Done · 0 passed. {_reasons(f, 'discover')}."
    elif key == "verify":
        into = f["discovered"] - f["dropped_discover"]
        if into == 0:
            return "skipped", "grey", "Skipped: nothing received from Discover."
        if f["confirmed"] == 0:
            return state, "amber", f"Done · 0 passed. {_reasons(f, 'verify')}."
    elif key == "review":
        if f["confirmed"] == 0:
            return "skipped", "grey", "Skipped: nothing received from Verify."
        if f["saved"] == 0:
            return state, "amber", f"Done · 0 ready. {_reasons(f, 'review')}."
    return state, None, None


def stages(run: m.ResearchRun, c: dict[str, int], f: dict[str, Any] | None = None) -> list[dict[str, Any]]:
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
        tone, note = None, None
        if f is not None and key in ("discover", "verify", "review"):
            state, tone, note = _judge(key, f, run, state)
        out.append({"key": key, "name": name, "state": state, "counts": _stage_counts(key, run, c, f),
                    "tone": tone, "note": note})
    return out


def _stage_counts(key: str, run: m.ResearchRun, c: dict[str, int], f: dict[str, Any] | None = None) -> dict[str, int]:
    if key == "query":
        return {"requested": query_of(run)["count"]}
    f = f or {"discovered": 0, "dropped_discover": 0, "dropped_verify": 0, "confirmed": 0, "saved": 0}
    if key == "discover":
        report = run.report or {}
        sources = report.get("sources") or []
        return {
            "found": f["discovered"],  # every website offered, whatever became of it
            "checked": f["discovered"] - f["dropped_discover"],
            "seconds": int(report.get("elapsed_s") or 0),
            "sources_ok": sum(1 for x in sources if x["state"] == "answering"),
            "sources_total": len(sources),
        }
    if key == "verify":
        return {
            "checked": f["confirmed"] + f["dropped_verify"], "passed": f["confirmed"],
            "with_contact": c.get("with_contact", 0), "verified": c.get("verified", 0),
        }
    if key == "review":
        # saved: rows kept for review. verified and ready are the gate's own numbers: ready is verified and not yet sent.
        return {"duplicates_removed": c.get("duplicates_removed", 0), "saved": c.get("organisations", 0),
                "verified": c.get("verified", 0), "ready": c.get("ready", 0), "in": f["confirmed"]}
    return {"approved": c.get("approved", 0), "sent": c.get("sent", 0)}


def _outreach_stage(stage: dict[str, Any], g: dict[str, Any], c: dict[str, int]) -> dict[str, Any]:
    """The Outreach card follows the approval gate: it waits for a person, sends, and is done when sent."""
    state = g["state"]
    stage["counts"] = {"approved": c.get("approved", 0), "sent": c.get("sent", 0), "ready": g["ready"]}
    if state == gate.AWAITING:
        stage |= {"state": "waiting", "tone": "amber", "note": f"Waiting for your approval · {g['ready']} ready"}
    elif state in (gate.APPROVED, gate.SENDING):
        stage |= {"state": "running", "tone": None, "note": "Sending to the Outreach Agent"}
    elif state == gate.SENT:
        stage |= {"state": "done", "tone": None, "note": g["note"]}
    elif state == gate.NOTHING:
        stage |= {"state": "skipped", "tone": "grey", "note": g["note"] or "Nothing to send."}
    elif state == gate.CANCELLED:
        stage |= {"state": "skipped", "tone": "grey", "note": "Cancelled. Nothing was sent."}
    return stage


def counts(session: Session, run: m.ResearchRun) -> dict[str, int]:
    """The run's numbers, all from `gate.tally_rows` over the same rows the Review table and the approve buttons use,
    plus what the funnel checked. Nothing here is counted by a second query."""
    t = gate.tally_rows(gate.numbered(session, run.id))
    f = funnel(session, run)
    duplicates = session.scalar(
        select(func.count()).select_from(m.ResearchResult).where(m.ResearchResult.run_id == run.id, m.ResearchResult.status == Status.DUPLICATE)
    ) or 0
    return {
        "sent": t["sent"],
        "organisations": t["saved"],
        "with_contact": t["with_contact"],
        "verified": t["verified"],
        "ready": t["ready"],
        "duplicates_removed": duplicates,
        "approved": t["approved"],
        # Every saved organisation was looked at, so the sites checked are never fewer than the organisations saved.
        "checked": max(f["confirmed"] + f["dropped_verify"], t["saved"]),
        "not_checked": f["dropped_discover"],
    }


def _where(run: m.ResearchRun) -> str:
    q = run.query or {}
    if q.get("world"):
        return "worldwide"
    place = q.get("city") or q.get("area")
    return f"in {place}" if place else "on the websites you gave"


def ranking_note(run: m.ResearchRun) -> str:
    """What is true about the ranking that was asked for: its source, or that there is none and what was used instead."""
    found = (run.report or {}).get("ranking")
    if not found:
        return ""
    if found.get("status") == "found":
        return (f" Ranking source: {found.get('title') or found.get('source_url')} ({found.get('source_type')}), "
                f"dated {found.get('published')}, {found.get('source_url')}, read {str(found.get('fetched_at') or '')[:10]}.")
    return f" {found.get('note')} {found.get('criteria')}"


def summary(run: m.ResearchRun, c: dict[str, int], g: dict[str, Any] | None = None) -> str:
    """The chat's answer about a finished run. Written from the counts above, never by a model."""
    place = _where(run)
    if run.status != "completed":
        return f"The search did not finish. {run.alert or ''}".strip()
    if not c["organisations"] and g and "already saved" in (g.get("note") or ""):
        return f"I found no new organisations {place}. {g['note']}"
    if not c["organisations"]:
        return (f"I found no organisations {place}. {run.alert or 'Nothing was made up to fill the gap.'} Try a wider area, another "
                "kind of organisation, or a different spelling.").strip() + ranking_note(run)
    n = c["organisations"]
    noun = "organisation" if n == 1 else "organisations"
    seconds = int((run.report or {}).get("elapsed_s") or 0)
    took = f" in {seconds} s" if seconds else ""
    text = f"Found {n} {noun} {place}{took}. " + gate_text.contact_line(
        checked=c.get("checked", n), with_contact=c["with_contact"], verified=c["verified"], not_checked=c.get("not_checked", 0))
    text += " I have not guessed any." if c["with_contact"] < n else ""
    asked = (run.query or {}).get("asked")
    if asked:
        text += f" You asked for {asked}; one run holds {(run.query or {}).get('limit')}, so the rest can come in a follow-up run."
    return text + ranking_note(run) + " Review and approve on the left."


def _contact(hit: dict[str, Any], *extra: str) -> dict[str, Any]:
    """One email or phone with the page it was read from and the words around it."""
    out = {"value": hit.get("value"), "source_url": hit.get("source_url"), "snippet": (hit.get("snippet") or "")[:300]}
    out.update({k: hit.get(k) for k in extra})
    return out


def _sent_times(session: Session, company_ids: list[int]) -> dict[int, str]:
    from app.kit import kit  # here, not at the top: the kit imports this module

    if not company_ids:
        return {}
    log = kit.m.HandoffLog
    wanted = {review.lead_id(i): i for i in company_ids}
    found = session.execute(
        select(log.lead_id, func.max(log.created_at))
        .where(log.lead_id.in_(wanted), log.to_target == "outreach", log.status == "sent").group_by(log.lead_id)
    ).all()
    return {wanted[lead]: at.isoformat(timespec="seconds") + "Z" for lead, at in found if at}


_FIELDS = (("company_name", "name"), ("website", "website"), ("business_type", "kind"), ("location", "location"),
           ("address", "address"), ("email", "email"), ("phone", "phone"))
_PROOF = ("status", "value", "source_url", "source_type", "fetched_at", "snippet", "method", "note", "conflicts", "also_listed_in")


def evidence_of(extra: dict[str, Any] | None) -> dict[str, Any]:
    """Every value of a row with where it came from: the page, when it was fetched, the exact words and the kind of
    source. A value that was not found says so; one known only from a secondary source says that."""
    fields = (extra or {}).get("fields") or {}
    out: dict[str, Any] = {}
    for stored, shown in _FIELDS:
        field = fields.get(stored) or {}
        item = {k: field.get(k) for k in _PROOF if field.get(k) is not None}
        if not item.get("value"):
            item = {"status": "not_found", "value": None, "note": sources.NOT_FOUND}
        elif item.get("snippet"):
            item["snippet"] = str(item["snippet"])[:300]
        out[shown] = item
    if (extra or {}).get("ranking"):
        out["ranking"] = extra["ranking"]
    return out


def rows(session: Session, run: m.ResearchRun) -> list[dict[str, Any]]:
    """The organisations found so far, as the left panel's table needs them."""
    found = session.execute(
        select(m.CompanyFound, m.ResearchResult)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.ResearchResult.run_id == run.id, m.ResearchResult.status != Status.DUPLICATE)
        .order_by(m.CompanyFound.id)
    ).all()
    out = []
    sent_at = _sent_times(session, [c.id for c, _ in found])
    recheck = WebSettings.from_env().recheck_days
    verdict = {row["id"]: row for row in gate.numbered(session, run.id)}  # the gate's own verdict, not a second one
    for number, (c, r) in enumerate(found, 1):
        web = c.source == "web"
        extra = (c.extra or {}) if web else {}
        reason = verdict[c.id]["blocker"] if web and c.id in verdict else "Not a web result."
        email, phone = review.contacts(session, c)
        fields = extra.get("fields") or {}
        kind_ok = (fields.get("business_type") or {}).get("status") == "verified"
        country = extra.get("country")
        age = review.age_days(c)
        out.append({
            "id": c.id,
            "name": c.name,
            "city": c.city,
            "website": (fields.get("website") or {}).get("value") or c.domain,
            "email": email,
            "phone": phone,
            "verified": web and reason is None,
            "approvable": web and reason is None,  # the same word, as the gate's rows spell it
            "blocker": reason,
            "reason": reason,  # why it cannot be approved, or None
            "caution": verdict[c.id]["caution"] if web and c.id in verdict else None,  # e.g. the searched place is not shown
            "checked_by": extra.get("checked_by") or ("code" if web else None),
            "note": None if kind_ok or reason else "Its website mentions this kind of organisation but does not describe itself as one.",
            "review_status": r.review_status,
            "number": number,
            "emails": [_contact(h, "kind", "source_type", "fetched_at", "method") for h in (extra.get("contacts") or {}).get("emails", [])],
            "phones": [_contact(h, "source_type", "fetched_at", "method") for h in (extra.get("contacts") or {}).get("phones", [])],
            "sent_at": sent_at.get(c.id),
            "batch": int(extra.get("batch") or 1),
            "rank": (extra.get("ranking") or {}).get("value"),
            "listed_only": bool(extra.get("listed_only")),
            "country": country,
            "country_name": geo.country_name(country),
            "country_basis": extra.get("country_basis"),
            "compliance_note": compliance.note(country) if web else None,
            "blocked": compliance.is_blocked(country),
            "checked_at": extra.get("checked_at"),
            "stale": age is not None and age > recheck,  # read again before it is sent
            "found_via": extra.get("found_via"),
            "evidence": evidence_of(extra) if web else {},
        })
    return out


def progress_line(run: m.ResearchRun, c: dict[str, int], f: dict[str, Any]) -> dict[str, str] | None:
    """One line about the run in progress, from its own counts: "Verified 34 of 100 · batch 2 of 4 · 212 websites, 95 s".
    None once the run is not running."""
    if run.status != "running":
        return None
    report = run.report or {}
    seconds = int(round(report.get("elapsed_s") or 0))
    wanted = query_of(run)["count"]
    info = report.get("batches") or {}
    size, total = int(info.get("size") or 0), int(info.get("total") or 1)
    discovering = (report.get("phase") or {}).get("discover", "running") == "running"
    if size and total > 1:
        batch = f" · batch {min(total, c['organisations'] // size + 1)} of {total}"
        sites = f" · {f['discovered']} websites" if f["discovered"] else ""
        return {"stage": "discover" if discovering else "verify",
                "text": f"Verified {c['verified']} of {wanted}{batch} · {c['organisations']} found{sites}, {seconds} s"}
    if discovering:
        sites = f"{f['discovered']} websites so far, " if f["discovered"] else ""
        return {"stage": "discover", "text": f"Discover: {c['organisations']} of {wanted} found, {sites}{seconds} s"}
    into = f["discovered"] - f["dropped_discover"]
    return {"stage": "verify", "text": f"Verify: {f['confirmed'] + f['dropped_verify']} of {into} checked, {seconds} s"}


def snapshot(session: Session, run: m.ResearchRun) -> dict[str, Any]:
    from app.services import known  # here: known reads the review rules this module's neighbours use

    c = counts(session, run)
    f = funnel(session, run)
    g = gate.view(session, run)
    f["ready"] = g["ready"]
    stage_list = stages(run, c, f)
    stage_list[-1] = _outreach_stage(stage_list[-1], g, c)
    return {
        "run_id": run.id,
        "session_id": run.session_id,
        "status": run.status,
        "stage": run.stage,
        "alert": run.alert,
        "query": query_of(run),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "stages": stage_list,
        "gate": g,
        "counts": c,
        "funnel": f,
        "rows": rows(session, run),
        # Organisations this search met that were already saved by an earlier run, with where they are now.
        "known": known.for_run(session, run),
        "progress": progress_line(run, c, f),
        "batches": g.get("batches") or [],
        "ranking": (run.report or {}).get("ranking"),
        "listings": (run.report or {}).get("listings") or [],
        "limits": {"max_per_run": WebSettings.from_env().max_per_run, "batch_size": WebSettings.from_env().batch_size,
                   "recheck_days": WebSettings.from_env().recheck_days},
        "guidance": compliance.guidance(),
        "pass": (run.report or {}).get("pass"),
        "finished": run.status in FINISHED,
        "summary": summary(run, c, g) if run.status in FINISHED else None,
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
    if prev is None or prev.get("gate") != cur.get("gate"):
        events.append(("gate.updated", {"run_id": run_id, "gate": cur["gate"]}))
    if cur["finished"] and not (prev and prev["finished"]):
        events.append(("run.finished", {"run_id": run_id, "status": cur["status"], "summary": cur["summary"],
                                        "counts": cur["counts"]}))  # fmt: skip
    return events
