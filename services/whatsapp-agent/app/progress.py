"""Where each lead has got to, worked out from what is stored. Nothing here is ticked by hand."""
from collections import defaultdict
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.events.models import EventType

from app import models as m
from app.services.flow import State

Step = Literal["done", "now", "skipped", "todo"]
WAITING = (State.TRUCKS, State.TRACKING, State.TIMING, State.CALL)
REASONS = {"asked_for_person": "Asked for a person", "asks_price": "Asked about price",
           "asks_demo": "Asked for a demo", "asks_contract": "Asked about the contract", "upset": "Is upset",
           "call_wanted_but_no_phone_number": "Wants a call, number is hidden", "question": "Asked a question",
           "sent_by_owner": "You passed it on"}


class Progress(BaseModel):
    id: int
    phone: str
    name: str | None
    language: str
    state: str
    sources: list[str]
    created_at: datetime  # when the lead arrived
    updated_at: datetime
    # received, analysed, contacted, greeted, followed up, passed on
    steps: list[Step]
    destination: Literal["calling", "handoff"] | None
    note: str | None
    label: str
    need: str | None
    budget: str | None
    timeline: str | None
    consent: bool | None
    followup_consent: bool | None
    # Written by the AI while chatting; empty for scripted chats.
    interest: str | None
    summary: str | None
    next_step: str | None


def _one(conv: m.Conversation, messages: list, event: m.OutboxEvent | None) -> Progress:
    state = State(conv.state)
    lead = conv.lead or {}
    inbound = [status for direction, _, status in messages if direction == "in"]
    outbound = [(sender, status) for direction, sender, status in messages if direction == "out"]
    sent = any(status == "sent" for _, status in outbound)
    pending = any(status == "pending" for _, status in outbound)
    nudges = [status for sender, status in outbound if sender == "followup"]

    analysed: Step = "now" if "queued" in inbound and not outbound else "done"
    contacted: Step = "done" if inbound or outbound else "todo"
    greeted: Step = "done" if sent else "now" if pending or "queued" in inbound else "todo"

    followed: Step = "todo"
    if "sent" in nudges:
        followed = "done"
    elif "pending" in nudges:
        followed = "now"
    elif sent and state in WAITING:
        followed = "skipped" if conv.followups_sent >= 99 else "now"  # 99: they asked not to be nudged
    elif sent and state != State.NEW:
        followed = "skipped"

    destination, note, passed = None, None, "todo"
    if event is not None:
        destination = "calling" if event.type == EventType.CALL_REQUESTED else "handoff"
        reason = event.payload.get("reason")
        called = "You passed it on" if reason == "sent_by_owner" else "Lead agreed to a call"
        note = called if destination == "calling" else REASONS.get(reason, "Needs a person")
        passed = "done" if event.published_at else "now"
    elif state == State.HANDED_OFF:
        destination, note, passed = "handoff", "A salesperson took over", "done"
    elif state == State.CALL_REQUESTED:
        destination, note, passed = "calling", "Lead agreed to a call", "now"

    if state == State.OPTED_OUT:
        label = "Opted out"
    elif state == State.DECLINED:
        label = "Declined"
    elif destination:
        name = "Calling" if destination == "calling" else "Handoff"
        label = f"Sent to {name}" if passed == "done" else f"Sending to {name}"
    elif not inbound and not outbound:
        label = "No consent, not contacted" if lead.get("opted_in") is not True else "Not contacted"
    elif pending:
        label = "Sending message"
    elif outbound and not sent:
        label = "Sending failed"
    else:
        label = "Waiting for reply" if sent else "Waiting for the agent"

    return Progress(
        id=conv.id, phone=conv.phone, name=conv.name, language=conv.language, state=conv.state,
        sources=lead.get("sources") or [s for s in [lead.get("source")] if s], created_at=conv.created_at,
        updated_at=conv.updated_at,
        steps=["done", analysed, contacted, greeted, followed, passed],
        destination=destination, note=note, label=label,
        need=conv.answers.get("requirement") or conv.answers.get("product_interest"),
        budget=conv.answers.get("budget"), timeline=conv.answers.get("timeline"),
        consent=False if state == State.OPTED_OUT else lead.get("opted_in"),
        followup_consent=lead.get("followup_consent"),
        interest=lead.get("interest_level") if lead.get("interest_level") != "unknown" else None,
        summary=lead.get("summary"), next_step=lead.get("next_step"),
    )


def progress(session: Session, limit: int) -> list[Progress]:
    convs = session.scalars(
        select(m.Conversation).order_by(m.Conversation.updated_at.desc(), m.Conversation.id.desc()).limit(limit)
    ).all()
    ids = [c.id for c in convs]
    messages: dict[int, list] = defaultdict(list)
    for conversation_id, *rest in session.execute(
        select(m.Message.conversation_id, m.Message.direction, m.Message.sender, m.Message.status)
        .where(m.Message.conversation_id.in_(ids))
    ):
        messages[conversation_id].append(tuple(rest))
    events = {e.conversation_id: e for e in session.scalars(  # the latest one wins
        select(m.OutboxEvent)
        .where(m.OutboxEvent.conversation_id.in_(ids),
               m.OutboxEvent.type.in_([EventType.CALL_REQUESTED, EventType.HANDOFF_REQUESTED]))
        .order_by(m.OutboxEvent.id)
    )}
    return [_one(c, messages[c.id], events.get(c.id)) for c in convs]
