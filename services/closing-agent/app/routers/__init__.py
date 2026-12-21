"""Closing Agent screens: drafts, proposals and numbers. Everything here is a draft; nothing is sent."""

from collections import Counter
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import ActionError

from app.kit import kit

router = APIRouter(prefix="/closing", tags=["closing"])
PRICE_TEXT = "To be added by the salesperson"
KINDS = ("proposal", "template", "objection", "followup")


class ProposalIn(BaseModel):
    lead_id: str = Field(min_length=1, max_length=64)
    company: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=2000, description="From the hand-over brief. No prices.")


def _rows(s: Any) -> list[Any]:
    return list(s.query(kit.m.WorkItem).filter(kit.m.WorkItem.kind.in_(KINDS)).order_by(kit.m.WorkItem.id.desc()).all())


async def _items() -> list[dict[str, Any]]:
    return await kit.db(lambda s: [kit.work_item_view(r) for r in _rows(s)])


@router.get("/drafts")
async def drafts() -> list[dict[str, Any]]:
    """Follow-ups waiting for a person's approval."""
    return [i for i in await _items() if i["kind"] == "followup" and i["status"] == "draft"]


@router.post("/proposals", status_code=201)
async def create_proposal(body: ProposalIn) -> dict[str, Any]:
    content = {
        "company": body.company,
        "summary": body.summary,
        "sections": ["Understanding of your needs", "What we propose", "Next steps"],
        "price": PRICE_TEXT,
        "doc": {"mock": True, "label": "Mock Google Docs link (no real document was made)", "url": None},
    }
    try:
        return kit.save_work_item("proposal", f"Proposal: {body.company}", content, lead_id=body.lead_id)
    except ActionError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/stats")
async def stats() -> dict[str, Any]:
    items = await _items()
    by_kind = {k: dict(Counter(i["status"] for i in items if i["kind"] == k)) for k in KINDS}
    waiting = sum(1 for i in items if i["status"] == "draft")
    approved = sum(1 for i in items if i["status"] == "approved")
    decided = approved + sum(1 for i in items if i["status"] == "rejected")
    return {
        "total": len(items),
        "waiting": waiting,
        "approved": approved,
        "rejected": decided - approved,
        "approval_rate": round(100 * approved / decided) if decided else None,
        "by_kind": by_kind,
        "kinds": [{"name": k, "value": sum(by_kind[k].values())} for k in KINDS],
    }


@router.get("/overview")
async def overview() -> dict[str, Any]:
    s = await stats()
    return {"counts": s["by_kind"], "waiting": s["waiting"], "total": s["total"]}
