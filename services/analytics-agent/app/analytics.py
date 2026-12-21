"""Read-only numbers from the other agents' outboxes: funnel, lost leads, fix list, weekly report, Slack post."""

import os
from collections import defaultdict
from typing import Any

import httpx

from cargoflow_shared.agent_kit.actions import PEERS

STAGES = ["research", "outreach", "whatsapp", "calling", "qualifier", "handoff", "closing"]
LOST_TARGETS = {"nurture"}
LOST_STATUS = {"rejected"}
LOST_TRIGGERS_HINT = ("blocked", "opt", "no_consent", "dnd")


async def fetch_outboxes() -> dict[str, list[dict[str, Any]] | None]:
    """Every agent's /outbox. An agent that does not answer is None (unavailable), never zero."""
    out: dict[str, list[dict[str, Any]] | None] = {}
    async with httpx.AsyncClient(timeout=3.0) as client:
        for name, port in PEERS.items():
            try:
                r = await client.get(f"http://{name}-agent:{port}/outbox")
                r.raise_for_status()
                out[name] = list(r.json())
            except Exception:
                out[name] = None
    return out


def funnel(boxes: dict[str, list[dict[str, Any]] | None]) -> dict[str, Any]:
    """Leads that reached each stage = distinct leads some agent handed to it. Research counts what it sent on."""
    reached: dict[str, set[str]] = defaultdict(set)
    for name, items in boxes.items():
        for i in items or []:
            if i.get("status") == "rejected":
                continue
            reached[str(i.get("to"))].add(str(i.get("lead_id")))
            if name == "research":
                reached["research"].add(str(i.get("lead_id")))
    unavailable = sorted(k for k, v in boxes.items() if v is None)
    stages: list[dict[str, Any]] = []
    prev: int | None = None
    for s in STAGES:
        n: int | None = None if (s in unavailable and s != "closing") else len(reached[s])
        if s == "research" and boxes.get("research") is None:
            n = None
        conv = round(100 * n / prev, 1) if (n is not None and prev) else None
        stages.append({"stage": s, "leads": n, "conversion_pct": conv, "from": STAGES[STAGES.index(s) - 1] if s != "research" else None})
        prev = n  # a stage nobody answered for breaks the chain: no guessed conversion across it
    worst = min((x for x in stages if x["conversion_pct"] is not None), key=lambda x: x["conversion_pct"], default=None)
    return {
        "stages": stages,
        "nurture": len(reached["nurture"]),
        "biggest_drop": None if worst is None else {"stage": worst["stage"], "from": worst["from"], "conversion_pct": worst["conversion_pct"]},
        "unavailable": unavailable,
    }


def lost(boxes: dict[str, list[dict[str, Any]] | None]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for name, items in boxes.items():
        for i in items or []:
            if i.get("to") in LOST_TARGETS or i.get("status") in LOST_STATUS:
                rows.append({
                    "lead_id": i.get("lead_id"), "from": name, "to": i.get("to"), "reason": i.get("reason") or "",
                    "status": i.get("status"), "created_at": i.get("created_at"),
                })
    rows.sort(key=lambda r: r["created_at"] or "", reverse=True)
    by_from: dict[str, int] = defaultdict(int)
    for r in rows:
        by_from[r["from"]] += 1
    return {
        "rows": rows[:200], "total": len(rows),
        "by_agent": [{"name": k, "value": v} for k, v in sorted(by_from.items(), key=lambda kv: -kv[1])],
        "unavailable": sorted(k for k, v in boxes.items() if v is None),
    }


def fixes(boxes: dict[str, list[dict[str, Any]] | None]) -> list[dict[str, Any]]:
    """Plain rules over the real numbers. Each item cites the numbers it came from."""
    f = funnel(boxes)
    out: list[dict[str, Any]] = []
    drop = f["biggest_drop"]
    if drop and drop["conversion_pct"] < 50:
        out.append({
            "title": f"Weakest step: {drop['from']} → {drop['stage']}", "severity": "high",
            "numbers": f"Only {drop['conversion_pct']}% of leads reach {drop['stage']} from {drop['from']}.",
            "action": f"Review how the {drop['from']} agent hands leads on, and what the {drop['stage']} agent needs to take them.",
        })
    for name, items in boxes.items():
        stuck = [i for i in items or [] if i.get("status") in ("pending_approval", "pending_delivery")]
        if stuck:
            out.append({
                "title": f"Slow hand-overs from {name}", "severity": "medium",
                "numbers": f"{len(stuck)} of {len(items or [])} hand-overs from {name} are still waiting.",
                "action": "Approve or deliver the waiting hand-overs; leads go cold when they sit.",
            })
    if f["nurture"]:
        out.append({
            "title": "Leads sent to long nurture", "severity": "low",
            "numbers": f"{f['nurture']} lead(s) were passed to Nurture.",
            "action": "Check the Lost deals tab for the reasons and fix the most common one.",
        })
    if f["unavailable"]:
        out.append({
            "title": "Some agents did not answer", "severity": "low",
            "numbers": f"Not reachable: {', '.join(f['unavailable'])}. Their numbers are missing, not zero.",
            "action": "Check those services are running before trusting the funnel.",
        })
    rank = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda x: rank[x["severity"]])


def report_text(boxes: dict[str, list[dict[str, Any]] | None]) -> str:
    f = funnel(boxes)
    lines = ["Weekly funnel report"]
    for s in f["stages"]:
        conv = "" if s["conversion_pct"] is None else f" ({s['conversion_pct']}% of {s['from']})"
        lines.append(f"- {s['stage']}: {'not available' if s['leads'] is None else s['leads']}{conv}")
    lines.append(f"- passed to nurture: {f['nurture']}")
    if f["biggest_drop"]:
        d = f["biggest_drop"]
        lines.append(f"Biggest drop-off: {d['from']} → {d['stage']} at {d['conversion_pct']}%.")
    top = fixes(boxes)[:3]
    if top:
        lines.append("Fix list:")
        lines += [f"{n}. {x['title']} - {x['numbers']}" for n, x in enumerate(top, 1)]
    if f["unavailable"]:
        lines.append(f"Not reachable: {', '.join(f['unavailable'])}.")
    return "\n".join(lines)


async def post_to_slack(text: str) -> dict[str, Any]:
    """Posts only when SLACK_WEBHOOK_URL is set. Otherwise it is recorded as MOCK-posted, and says so."""
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return {"mock": True, "posted": False, "note": "MOCK: no Slack webhook configured, nothing was sent."}
    async with httpx.AsyncClient(timeout=5.0) as c:
        r = await c.post(url, json={"text": text})
        r.raise_for_status()
    return {"mock": False, "posted": True, "note": "Posted to Slack."}
