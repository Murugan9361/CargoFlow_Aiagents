from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from app import service
from app.kit import kit
from app.models import NurtureLead, NurtureMessage, NurtureOptOut, NurtureReply

router = APIRouter(tags=["nurture"])


@router.post("/nurture/leads", status_code=201)
async def add_lead(body: service.LeadIn) -> dict[str, Any]:
    return await service.intake(kit, body)


@router.get("/nurture/leads")
async def leads() -> list[dict[str, Any]]:
    await service.sync_inbox(kit)
    return await kit.db(lambda s: [service.lead_view(r) for r in s.scalars(select(NurtureLead).order_by(NurtureLead.id.desc()).limit(300))])


@router.get("/nurture/messages")
async def messages() -> list[dict[str, Any]]:
    def go(s: Any) -> list[dict[str, Any]]:
        service.refresh_messages(kit, s)
        return [service.message_view(r) for r in s.scalars(select(NurtureMessage).order_by(NurtureMessage.id.desc()).limit(300))]

    return await kit.db(go)


@router.post("/nurture/messages", status_code=201)
async def add_message(body: service.MessageIn) -> dict[str, Any]:
    return await service.draft_message(kit, body)


@router.post("/nurture/send-due")
async def send_due() -> dict[str, Any]:
    return await service.send_due(kit)


@router.get("/nurture/replies")
async def replies() -> list[dict[str, Any]]:
    def go(s: Any) -> list[dict[str, Any]]:
        return [
            {"id": r.id, "lead_id": r.lead_id, "text": r.text, "routed_to": r.routed_to, "trigger": r.trigger, "at": service.iso(r.at)}
            for r in s.scalars(select(NurtureReply).order_by(NurtureReply.id.desc()).limit(300))
        ]

    return await kit.db(go)


@router.post("/nurture/replies", status_code=201)
async def add_reply(body: service.ReplyIn) -> dict[str, Any]:
    return await service.reply(kit, body)


@router.get("/nurture/opt-outs")
async def opt_outs() -> list[dict[str, Any]]:
    return await kit.db(lambda s: [
        {"id": r.id, "lead_id": r.lead_id, "reason": r.reason, "at": service.iso(r.at)}
        for r in s.scalars(select(NurtureOptOut).order_by(NurtureOptOut.id.desc()))
    ])


@router.post("/nurture/opt-out")
async def add_opt_out(body: service.OptOutIn) -> dict[str, Any]:
    return await service.opt_out(kit, body)


@router.get("/nurture/stats")
async def stats() -> dict[str, Any]:
    await service.sync_inbox(kit)
    return await service.stats(kit)
