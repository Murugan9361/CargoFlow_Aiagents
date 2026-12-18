"""Ready-made actions: save what the agent wrote as a draft that waits for a person.

Nothing is sent to anyone. The agent writes the content, the service stores it (refusing any price),
and the owner approves or rejects it on the agent's page.
"""
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel

from cargoflow_shared.agent_kit.kit import Action, AgentKit


def draft_action(
    get_kit: Callable[[], AgentKit],
    *,
    name: str,
    kind: str,
    description: str,
    params: type[BaseModel],
    title: Callable[[dict[str, Any]], str],
    noun: str,
) -> Action:
    """An action that stores the arguments it was given as a work item of `kind`, waiting for approval."""

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        lead = args.get("lead_id")
        item = get_kit().save_work_item(kind, title(args), args, lead_id=lead, status="draft")
        return {"item_id": item["id"], "message": f"{noun} #{item['id']} saved as a draft. Nothing was sent; it waits for your approval."}

    return Action(name=name, description=description, handler=handler, params=params, refreshes=["work-items"])


Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


# ---- Qualifier: the score is added up in code, the model only supplies the six factor points ------------

SCORE_LIMITS = {"business_type": 20, "contact_role": 20, "size": 15, "pain": 15, "timeline": 15, "budget_fit": 15}


def score_total(factors: dict[str, int]) -> int:
    """Sum of the six factors, each clamped to its own limit. 100 at most."""
    return sum(max(0, min(int(factors.get(k, 0)), cap)) for k, cap in SCORE_LIMITS.items())


def score_lead_action(get_kit: Callable[[], AgentKit], params: type[BaseModel]) -> Action:
    from cargoflow_shared.flow import route_for_score

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        factors = {k: args.get(k, 0) for k in SCORE_LIMITS}
        total = score_total(factors)
        edge = route_for_score(total)
        nxt = edge.to if edge else None
        content = {"factors": factors, "total": total, "route": nxt, "notes": args.get("notes", "")}
        item = get_kit().save_work_item("score", f"Score {total}: {args.get('lead_id') or 'lead'}", content,
                                        lead_id=args.get("lead_id"), status="done")  # fmt: skip
        track = " (long nurture track)" if total < 40 else ""
        where = f"Route: {nxt}{track}." if nxt else "Not passed on."
        return {
            "item_id": item["id"],
            "message": f"Score {total}/100. {where}",
            "reply_update": {"score": total, "suggested_next": nxt, "payload": {"factors": factors}},
        }

    return Action(
        name="score_lead",
        description="Score a lead with six factors. Give points only; the total and the route are worked out by the service. "
        "Limits: " + ", ".join(f"{k} {v}" for k, v in SCORE_LIMITS.items()),
        handler=handler, params=params, refreshes=["work-items"],
    )  # fmt: skip


# ---- Handoff: a brief for the salesperson. The owner comes from the user's words, never invented ------

def prepare_handoff_action(get_kit: Callable[[], AgentKit], params: type[BaseModel]) -> Action:
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        kit = get_kit()
        owner = (args.get("owner") or "").strip()
        item = kit.save_work_item("handoff_brief", f"Brief: {args.get('lead_id') or args.get('company') or 'lead'}",
                                  {**args, "owner": owner or None, "slack_alert": "mock (not sent)"},
                                  lead_id=args.get("lead_id"), status="draft")  # fmt: skip
        kit.sync(lambda s: kit.audit(s, "agent", "slack.alert.mock", item=item["id"], owner=owner or None))
        who = f"for {owner}" if owner else "with no owner yet (ask who should take it)"
        return {"item_id": item["id"], "message": f"Handoff brief #{item['id']} saved {who}. Slack alert is a mock; nothing was sent."}

    return Action(
        name="prepare_handoff",
        description="Write the brief a salesperson needs for a hot lead. Only set owner if the user named one.",
        handler=handler, params=params, refreshes=["work-items"],
    )  # fmt: skip


# ---- Analytics: read-only funnel counts from the other agents -----------------------------------------

PEERS = {"research": 8001, "ad": 8002, "outreach": 8003, "whatsapp": 8004, "calling": 8005, "qualifier": 8006,
         "handoff": 8007, "nurture": 8008, "closing": 8009}  # fmt: skip


def funnel_report_action(get_kit: Callable[[], AgentKit], params: type[BaseModel]) -> Action:
    import httpx

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=3.0) as client:
            for name in PEERS:
                try:
                    r = await client.get(f"http://{name}-agent:{PEERS[name]}/outbox")
                    r.raise_for_status()
                    items = r.json()
                    rows[name] = {"handed_over": len(items), "pending": sum(1 for i in items if i.get("status") != "delivered")}
                except Exception:
                    rows[name] = None  # not reachable: shown as unknown, never as zero
        reachable = {k: v for k, v in rows.items() if v is not None}
        get_kit().save_work_item("report", "Funnel report", {"stages": rows}, status="done")
        lines = ", ".join(f"{k} {v['handed_over']}" for k, v in reachable.items()) or "no agent answered"
        down = [k for k, v in rows.items() if v is None]
        tail = f" Not reachable: {', '.join(down)}." if down else ""
        return {"message": f"Handovers sent so far: {lines}.{tail}", "stages": rows}

    return Action(
        name="funnel_report",
        description="Count how many leads each agent has handed over. Read-only.",
        handler=handler, params=params, refreshes=["work-items"],
    )  # fmt: skip
