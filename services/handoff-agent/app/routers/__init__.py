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
