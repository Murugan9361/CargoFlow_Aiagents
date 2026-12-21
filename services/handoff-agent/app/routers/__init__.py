from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app import service
from app.kit import kit
from app.models import Assignment

router = APIRouter(tags=["handoff"])


class Pickup(BaseModel):
    owner: str | None = None


@router.post("/assignments", status_code=200)
async def assign_lead(body: service.LeadIn) -> dict[str, Any]:
    return await _run(lambda: service.assign(kit, body))


@router.get("/assignments")
async def list_assignments(status: str | None = None) -> list[dict[str, Any]]:
    def go(s: Any) -> list[dict[str, Any]]:
        q = select(Assignment).order_by(Assignment.id.desc()).limit(200)
        if status:
            q = q.where(Assignment.status == status)
        return [service.view(r) for r in s.scalars(q)]

    return await kit.db(go)


@router.post("/assignments/{lead_id}/pickup")
async def pick_up(lead_id: str, body: Pickup | None = None) -> dict[str, Any]:
    return await _run(lambda: service.pickup(kit, lead_id, body.owner if body else None))


@router.post("/assignments/check-escalations")
async def check() -> list[dict[str, Any]]:
    return await service.check_escalations(kit)


async def _run(fn: Any) -> Any:
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(fn)


# ---- numbers and read-only views for the Handoff page ----------------------------------------------------


def _ist_day(value: Any, tzname: str) -> str:
    from datetime import UTC
    from zoneinfo import ZoneInfo

    return value.replace(tzinfo=UTC).astimezone(ZoneInfo(tzname)).date().isoformat()


@router.get("/handoff/stats")
async def handoff_stats() -> dict[str, Any]:
    from app import rules

    cfg = rules.load_config()
    limit = cfg["response_minutes"]

    def go(s: Any) -> dict[str, Any]:
        rows = list(s.scalars(select(Assignment).order_by(Assignment.id.desc())))
        picked = [r for r in rows if r.picked_up_at]
        quick = [r for r in picked if (r.picked_up_at - r.deadline_at).total_seconds() <= limit * 60]
        owners: dict[str, int] = {}
        days: dict[str, int] = {}
        for r in rows:
            name = r.owner or f"{r.team} queue"
            owners[name] = owners.get(name, 0) + 1
            day = _ist_day(r.created_at, cfg["timezone"])
            days[day] = days.get(day, 0) + 1
        return {
            "total": len(rows),
            "waiting": sum(1 for r in rows if r.status == "assigned"),
            "picked_up": sum(1 for r in rows if r.status == "picked_up"),
            "escalated": sum(1 for r in rows if r.status == "escalated" or r.escalated_at),
            "pickup_minutes": limit,
            "picked_in_time": len(quick),
            "pickup_in_time_pct": round(100 * len(quick) / len(picked)) if picked else None,
            "by_owner": [{"name": k, "value": v} for k, v in sorted(owners.items())],
            "per_day": [{"day": k, "value": v} for k, v in sorted(days.items())][-14:],
        }

    return await kit.db(go)


@router.get("/handoff/rules")
async def handoff_rules() -> dict[str, Any]:
    from app import rules

    cfg = rules.load_config()
    return {
        "timezone": cfg["timezone"],
        "working_days": cfg["working_days"],
        "work_start": cfg["work_start"],
        "work_end": cfg["work_end"],
        "response_minutes": cfg["response_minutes"],
        "next_day_deadline": cfg["next_day_deadline"],
        "escalate_after_minutes": cfg["escalate_after_minutes"],
        "demo_minutes": cfg["demo_minutes"],
        "teams": [{"key": k, "name": v["name"], "members": v.get("members", [])} for k, v in cfg["teams"].items()],
        "home_region": {"states": cfg["tamil_nadu_states"], "cities": cfg["tamil_nadu_cities"], "team": "chennai"},
        "sales_head": cfg["sales_head"],
        "slack_channel": cfg["slack_channel"],
        "rule_text": (
            f"Call the lead within {cfg['response_minutes']} minutes in working hours "
            f"({cfg['work_start']}-{cfg['work_end']}); if nobody picks up within {cfg['escalate_after_minutes']} "
            f"minutes the {cfg['sales_head']['name']} is alerted. Pricing is left to the salesperson."
        ),
    }


@router.get("/handoff/escalations")
async def handoff_escalations() -> dict[str, Any]:
    """Overdue assignments, plus passes that arrived with a trigger (price, demo, contract, person, upset...)."""
    from datetime import UTC, datetime

    now = datetime.now(UTC).replace(tzinfo=None)

    def go(s: Any) -> dict[str, Any]:
        overdue = [
            service.view(r) for r in s.scalars(select(Assignment).order_by(Assignment.id.desc()))
            if r.status == "escalated" or (r.status == "assigned" and r.escalate_at <= now)
        ]
        inbox = kit.m.InboxItem
        triggered = [
            {"lead_id": x.lead_id, "from": x.from_agent, "trigger": x.trigger, "reason": x.reason,
             "status": x.status, "received_at": x.received_at.isoformat()}
            for x in s.scalars(select(inbox).where(inbox.trigger.is_not(None)).order_by(inbox.id.desc()).limit(100))
        ]  # fmt: skip
        return {"overdue": overdue, "triggered": triggered}

    return await kit.db(go)
