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


# ---- Qualifier: the score is added up in code from the active Business Profile's scorecard ------------


def score_limits(profile: Any = None) -> dict[str, int]:
    """Factor key -> maximum points, from the active profile's scorecard (the weights add up to 100)."""
    from cargoflow_shared.profile import active_profile

    return {f.key: f.weight for f in (profile or active_profile()).scorecard}


def score_total(factors: dict[str, int], profile: Any = None) -> int:
    """Sum of the scorecard factors, each clamped to its own maximum. A missing factor scores 0, never a guess."""
    return sum(max(0, min(int(factors.get(k, 0) or 0), cap)) for k, cap in score_limits(profile).items())


def route_target(total: int, profile: Any = None) -> str:
    """Where a score goes: the profile's hand-over threshold or above to Handoff, anything lower to Nurture
    (below the nurture threshold it is the same agent on the slow long track)."""
    from cargoflow_shared.profile import active_profile

    t = (profile or active_profile()).thresholds
    return "handoff" if total >= t.hand_over else "nurture"


def score_lead_action(get_kit: Callable[[], AgentKit], params: type[BaseModel]) -> Action:
    from cargoflow_shared.flow import load_flow
    from cargoflow_shared.profile import active_profile

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        profile = active_profile()
        limits = score_limits(profile)
        given = args.get("factors") or {k: args[k] for k in limits if k in args}
        factors = {k: max(0, min(int(given.get(k, 0) or 0), cap)) for k, cap in limits.items()}
        unknown = [k for k in limits if k not in given]
        total = sum(factors.values())
        target = route_target(total, profile)
        edge = next((e for e in load_flow().outgoing("qualifier") if e.to == target), None)
        nxt = edge.to if edge else None
        track = "long_nurture" if nxt == "nurture" and total < profile.thresholds.nurture else None
        content = {"factors": factors, "unknown": unknown, "total": total, "route": nxt, "track": track,
                   "profile": profile.id, "notes": args.get("notes", "")}  # fmt: skip
        item = get_kit().save_work_item("score", f"Score {total}: {args.get('lead_id') or 'lead'}", content,
                                        lead_id=args.get("lead_id"), status="done")  # fmt: skip
        where = f"Route: {nxt}{' (long nurture track)' if track else ''}." if nxt else "Not passed on."
        return {
            "item_id": item["id"],
            "message": f"Score {total}/100 against the {profile.name} scorecard. {where}"
            + (f" Not shown in the conversation (scored 0): {', '.join(unknown)}." if unknown else ""),
            "reply_update": {"score": total, "suggested_next": nxt, "payload": {"factors": factors}},
        }

    return Action(
        name="score_lead",
        description="Score a lead against the Business profile's scorecard. Give `factors`: points per factor key, "
        "each within its maximum; leave out a factor the conversation did not show. The total and the route are "
        "worked out by the service.",
        handler=handler, params=params, refreshes=["work-items"],
    )  # fmt: skip


# ---- Calling: the permission check runs in code before any dial ----------------------------------------


def check_call_permission(consent: bool | None, asked_for_call: bool | None, dnd: bool | None, *, india: bool = True) -> tuple[bool, str]:
    """(allowed, reason). Call only a lead who consented or asked for a callback, and never one on the DND list.

    Unknown is never a yes: a missing consent flag blocks the call."""
    if dnd:
        return False, "the lead is on the Do Not Disturb list" if india else "the lead opted out of calls"
    if asked_for_call or consent:
        return True, "the lead asked for a call" if asked_for_call else "the lead has consented to calls"
    return False, "no consent and no callback request on record (cold calls are not allowed)"


def call_permission_action(get_kit: Callable[[], AgentKit], params: type[BaseModel]) -> Action:
    from cargoflow_shared.profile import active_profile

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        ok, reason = check_call_permission(args.get("consent"), args.get("asked_for_call"), args.get("dnd"),
                                           india=active_profile().compliance.india)  # fmt: skip
        nxt = None if ok else "nurture"
        item = get_kit().save_work_item("call_permission", f"{'Allowed' if ok else 'Blocked'}: {args.get('lead_id') or 'lead'}",
                                        {**args, "allowed": ok, "reason": reason, "route": nxt}, lead_id=args.get("lead_id"), status="done")  # fmt: skip
        msg = f"You may call: {reason}." if ok else f"Do not call: {reason}. Passing to Nurture."
        return {"item_id": item["id"], "allowed": ok, "message": msg,
                "reply_update": {"suggested_next": nxt}}  # fmt: skip

    return Action(
        name="check_call_permission",
        description="Check, before any dial, whether the lead may be called. Pass only what is on record; "
        "leave consent unset if unknown. The service decides.",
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
