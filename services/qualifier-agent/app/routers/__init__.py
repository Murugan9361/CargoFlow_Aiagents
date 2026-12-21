"""Scoring a lead against the Business Profile scorecard, and what the Qualifier page shows."""

import asyncio
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import ActionError, KitError
from cargoflow_shared.agent_kit.actions import route_target, score_limits, score_total
from cargoflow_shared.profile import active_profile

from app.kit import kit

router = APIRouter(tags=["scores"])


class ScoreIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    factors: dict[str, int]
    notes: str = Field(default="", max_length=300)
    trigger: str = Field(default="", max_length=60)


class RouteIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    to: str = Field(pattern="^(handoff|nurture)$")


class OverrideIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    new_total: int = Field(ge=0, le=100)
    reason: str = Field(min_length=5, max_length=300)


def _track(total: int, profile: Any) -> str | None:
    return "long_nurture" if route_target(total, profile) == "nurture" and total < profile.thresholds.nurture else None


def _band(total: int, profile: Any) -> str:
    t = profile.thresholds
    return "handoff" if total >= t.hand_over else ("nurture" if total >= t.nurture else "long_nurture")


@router.post("/scores", status_code=201)
async def score(body: ScoreIn) -> dict[str, Any]:
    profile = active_profile()
    limits = score_limits(profile)
    bad = [k for k in body.factors if k not in limits]
    if bad:
        raise HTTPException(422, f"Not on the scorecard: {', '.join(bad)}")
    over = [f"{k} (max {limits[k]})" for k, v in body.factors.items() if v < 0 or v > limits[k]]
    if over:
        raise HTTPException(422, f"Points outside the allowed range: {', '.join(over)}")
    factors = {k: int(body.factors.get(k, 0)) for k in limits}
    unknown = [k for k in limits if k not in body.factors]
    total = score_total(factors, profile)
    target = route_target(total, profile)
    track = _track(total, profile)
    content = {"factors": factors, "unknown": unknown, "total": total, "route": target, "track": track,
               "profile": profile.id, "notes": body.notes, "trigger": body.trigger}  # fmt: skip
    try:
        item = await asyncio.to_thread(
            kit.save_work_item, "score", f"Score {total}: {body.lead_id}", content, lead_id=body.lead_id, status="done"
        )
    except ActionError as e:
        raise HTTPException(422, str(e)) from e
    try:
        passed = await kit.pass_lead(
            lead_id=body.lead_id, to=target,
            reason=f"Scored {total}/100" + (" (long nurture track)" if track else ""),
            payload={"score": total, "factors": factors, "track": track, "notes": body.notes},
        )  # fmt: skip
    except KitError as e:
        raise HTTPException(e.status, str(e)) from e
    m = kit.m

    def mark(s: Any) -> int:
        rows = s.query(m.InboxItem).filter(m.InboxItem.lead_id == body.lead_id, m.InboxItem.status == "waiting").all()
        for r in rows:
            r.status, r.processed_at = "done", datetime.now(UTC).replace(tzinfo=None)
        return len(rows)

    await kit.db(mark)
    return {"item": item, "total": total, "route": target, "track": track, "handoff": passed}


@router.get("/scores")
async def scores() -> list[dict[str, Any]]:
    def go(s: Any) -> list[dict[str, Any]]:
        rows = s.query(kit.m.WorkItem).filter(kit.m.WorkItem.kind == "score").order_by(kit.m.WorkItem.id.asc()).all()
        seen: dict[str, list[int]] = {}
        out = []
        src: dict[str, str] = {}
        for i in s.query(kit.m.InboxItem).order_by(kit.m.InboxItem.id.asc()).all():
            src.setdefault(i.lead_id, i.from_agent)
        for r in rows:
            c = r.content or {}
            total = int(c.get("total", 0))
            prev = list(seen.get(r.lead_id or "", []))
            seen.setdefault(r.lead_id or "", []).append(total)
            out.append({
                "id": r.id, "lead_id": r.lead_id, "total": total, "route": c.get("route"), "track": c.get("track"),
                "factors": c.get("factors", {}), "unknown": c.get("unknown", []), "notes": c.get("notes", ""),
                "previous": prev, "source": src.get(r.lead_id or "", ""), "trigger": c.get("trigger", ""), "created_at": r.created_at.isoformat() if r.created_at else None,
            })  # fmt: skip
        return list(reversed(out))

    return await kit.db(go)


@router.get("/scores/stats")
async def stats() -> dict[str, Any]:
    profile = active_profile()
    rows = await scores()
    by = Counter(_band(r["total"], profile) for r in rows)
    per_day: Counter[str] = Counter()
    for r in rows:
        if r["created_at"]:
            per_day[r["created_at"][:10]] += 1
    waiting = await kit.db(lambda s: s.query(kit.m.InboxItem).filter(kit.m.InboxItem.status == "waiting").count())
    return {
        "total": len(rows),
        "average": round(sum(r["total"] for r in rows) / len(rows), 1) if rows else None,
        "waiting": waiting,
        "by_route": [{"name": n, "value": by.get(k, 0)} for k, n in
                     [("handoff", "To Handoff"), ("nurture", "To Nurture"), ("long_nurture", "Long nurture track")]],
        "per_day": [{"name": d, "value": v} for d, v in sorted(per_day.items())[-7:]],
    }  # fmt: skip


@router.get("/qualifier/rules")
async def rules() -> dict[str, Any]:
    p = active_profile()
    t = p.thresholds
    return {
        "profile": {"id": p.id, "name": p.name},
        "scorecard": [{"key": f.key, "label": f.label, "weight": f.weight, "hint": f.hint} for f in p.scorecard],
        "thresholds": {"hand_over": t.hand_over, "nurture": t.nurture},
        "routes": [
            {"band": f"{t.hand_over} to 100", "to": "handoff", "track": None, "text": "Goes to the Handoff Agent for a salesperson"},
            {"band": f"{t.nurture} to {t.hand_over - 1}", "to": "nurture", "track": "normal", "text": "Goes to Nurture on the normal track"},
            {"band": f"0 to {t.nurture - 1}", "to": "nurture", "track": "long_nurture", "text": "Goes to Nurture on the slow long track"},
        ],
    }  # fmt: skip


@router.post("/scores/route")
async def send_to(body: RouteIn) -> dict[str, Any]:
    """A person sends an already scored lead to Handoff or Nurture. The hand-over rules still apply."""
    rows = [r for r in await scores() if r["lead_id"] == body.lead_id]
    if not rows:
        raise HTTPException(404, "Score this lead first.")
    last = rows[0]
    try:
        passed = await kit.pass_lead(
            lead_id=body.lead_id, to=body.to, reason=f"Sent by a person at score {last['total']}/100",
            payload={"score": last["total"], "factors": last["factors"], "track": last["track"], "notes": last["notes"]},
        )  # fmt: skip
    except KitError as e:
        raise HTTPException(e.status, str(e)) from e
    return {"lead_id": body.lead_id, "to": body.to, "handoff": passed}


@router.post("/scores/override", status_code=201)
async def override(body: OverrideIn) -> dict[str, Any]:
    """Changing a score by hand needs a reason and a second person's approval. It is kept in the audit log."""
    rows = [r for r in await scores() if r["lead_id"] == body.lead_id]
    if not rows:
        raise HTTPException(404, "Score this lead first.")
    try:
        return await asyncio.to_thread(
            kit.save_work_item, "score_override", f"Override {rows[0]['total']} to {body.new_total}: {body.lead_id}",
            {"old_total": rows[0]["total"], "new_total": body.new_total, "reason": body.reason},
            lead_id=body.lead_id,
        )  # fmt: skip
    except ActionError as e:
        raise HTTPException(422, str(e)) from e
