from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app import scripts, service
from app.kit import kit
from app.models import Call

router = APIRouter(tags=["calling"])


@router.post("/calls")
async def queue_lead(body: service.LeadIn) -> dict[str, Any]:
    return await service.intake(kit, body)


@router.get("/calls")
async def list_calls(status: str | None = None) -> list[dict[str, Any]]:
    await service.sync_inbox(kit)  # leads the WhatsApp Agent passed here

    def go(s: Any) -> list[dict[str, Any]]:
        q = select(Call).order_by(Call.id.desc()).limit(300)
        if status:
            q = q.where(Call.status.in_(status.split(",")))
        return [service.view(r) for r in s.scalars(q)]

    return await kit.db(go)


@router.get("/calls/stats")
async def call_stats() -> dict[str, Any]:
    await service.sync_inbox(kit)
    return await service.stats(kit)


@router.post("/calls/{call_id}/outcome")
async def call_outcome(call_id: int, body: service.OutcomeIn) -> dict[str, Any]:
    return await service.record_outcome(kit, call_id, body)


@router.post("/calls/{call_id}/dial")
async def dial(call_id: int) -> dict[str, Any]:
    return await service.dial(kit, call_id)


@router.delete("/calls/{call_id}/recording")
async def delete_recording(call_id: int) -> dict[str, Any]:
    return await service.delete_recording(kit, call_id)


@router.get("/calling/settings")
async def calling_settings() -> dict[str, Any]:
    return await service.get_settings(kit)


class AutoCall(BaseModel):
    auto_call: bool


@router.put("/calling/settings")
async def set_calling_settings(body: AutoCall) -> dict[str, Any]:
    return await service.set_auto_call(kit, body.auto_call)


class ScriptBody(BaseModel):
    body: str


@router.get("/scripts")
async def scripts_list() -> dict[str, Any]:
    return await scripts.list_scripts(kit)


@router.put("/scripts/{key}")
async def scripts_save(key: str, body: ScriptBody) -> dict[str, Any]:
    return await scripts.save(kit, key, body.body)


@router.post("/scripts/{key}/publish")
async def scripts_publish(key: str) -> dict[str, Any]:
    return await scripts.publish(kit, key)


@router.post("/scripts/{key}/rollback")
async def scripts_rollback(key: str) -> dict[str, Any]:
    return await scripts.roll_back(kit, key)


@router.post("/scripts/{key}/test")
async def scripts_test(key: str) -> dict[str, Any]:
    return await scripts.test_script(kit, key)
