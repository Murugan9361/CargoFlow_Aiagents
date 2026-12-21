"""Puts a call or salesperson request into the Calling or Handoff agent's inbox."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.events.models import EventType

from app import models as m
from app.kit import kit

TRIGGERS = {"asked_for_person": "asks_person", "asks_price": "asks_price", "asks_demo": "asks_demo",
            "asks_contract": "asks_contract", "upset": "upset",
            "call_wanted_but_no_phone_number": "asks_person",
            "sent_by_owner": "asks_person"}


async def pass_on(row: m.OutboxEvent) -> None:
    if row.type not in (EventType.CALL_REQUESTED, EventType.HANDOFF_REQUESTED):
        return
    ref = f"wa-outbox-{row.id}"
    with Session(kit.engine) as session:
        if session.scalar(select(kit.m.HandoffLog.id).where(kit.m.HandoffLog.session_id == ref)):
            return  # already passed; only the publish is being retried
    calling = row.type == EventType.CALL_REQUESTED
    reason = row.payload.get("reason") or "lead asked for a call"
    await kit.pass_lead(
        lead_id=row.payload.get("lead_id") or f"wa-{row.conversation_id}",
        to="calling" if calling else "handoff",
        reason=reason,
        trigger=None if calling else TRIGGERS.get(reason, "cannot_answer_twice"),
        payload=row.payload,
        session_id=ref,
    )
