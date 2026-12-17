"""Applies an incoming message to the database: store it, advance the flow, queue replies and events."""
import logging
import re
import uuid

from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.models import EventType

from app import models as m
from app.adapters import WhatsAppProvider
from app.services.flow import State, detect_language, is_opt_out, next_turn

log = logging.getLogger(__name__)


def is_enabled(session: Session) -> bool:
    row = session.get(m.AgentSettings, 1)
    return row is None or row.enabled


def set_enabled(engine: Engine, value: bool) -> None:
    with Session(engine) as session, session.begin():
        session.merge(m.AgentSettings(id=1, enabled=value))


def normalize_phone(raw: object) -> str | None:
    digits = re.sub(r"\D", "", str(raw or "")).lstrip("0")
    if len(digits) == 10:
        digits = "91" + digits
    return digits if 11 <= len(digits) <= 15 else None


def _record(engine: Engine, phone: str, name: str | None, text: str, message_id: str) -> int:
    with Session(engine) as session, session.begin():
        conv = session.scalar(select(m.Conversation).where(m.Conversation.phone == phone).with_for_update())
        if conv is None:
            conv = m.Conversation(phone=phone, name=name, language="en", state=State.NEW, answers={})
            session.add(conv)
            session.flush()
        if session.scalar(select(m.Message.id).where(m.Message.provider_message_id == message_id)):
            return conv.id  # webhook redelivery: already applied

        conv.name = name or conv.name
        conv.language = detect_language(text, conv.language)
        conv.last_inbound_at = utcnow()
        conv.followups_sent = 0
        incoming = m.Message(
            conversation_id=conv.id, direction="in", sender="lead", text=text, provider_message_id=message_id, status="received"
        )
        session.add(incoming)
        session.flush()

        if not is_enabled(session) and not is_opt_out(text):
            return conv.id  # switched off: keep the message, say nothing

        before = State(conv.state)
        turn = next_turn(before, text, conv.language, conv.name)
        conv.state = turn.state
        if before == State.OPTED_OUT and turn.state == State.TRUCKS:
            conv.answers = {}
        if turn.answer:
            conv.answers = {**conv.answers, turn.answer[0]: turn.answer[1]}
        for reply in turn.replies:
            session.add(m.Message(conversation_id=conv.id, direction="out", sender="agent",
                                  text=reply, status="pending"))

        event = None
        if turn.state == State.CALL_REQUESTED and before != State.CALL_REQUESTED:
            event = (EventType.CALL_REQUESTED, {})
        elif turn.handoff_reason:
            event = (EventType.HANDOFF_REQUESTED, {"reason": turn.handoff_reason, "last_message": text})
        if event:
            session.add(m.OutboxEvent(
                conversation_id=conv.id,
                type=event[0],
                payload={"phone": phone, "name": conv.name, "language": conv.language,
                         "answers": conv.answers, "channel": "whatsapp", **event[1]},
                idempotency_key=f"whatsapp:{event[0]}:{conv.id}:{incoming.id}",
            ))
        return conv.id


def receive(engine: Engine, phone: str, name: str | None, text: str, message_id: str | None) -> int:
    message_id = message_id or f"local-{uuid.uuid4().hex}"
    try:
        return _record(engine, phone, name, text, message_id)
    except IntegrityError:
        # Two first messages from the same number raced; the retry sees the other one's row.
        return _record(engine, phone, name, text, message_id)


async def send_pending(engine: Engine, provider: WhatsAppProvider) -> None:
    with Session(engine) as session:
        rows = session.execute(
            select(m.Message, m.Conversation.phone)
            .join(m.Conversation, m.Conversation.id == m.Message.conversation_id)
            .where(m.Message.status == "pending")
            .order_by(m.Message.id)
            .with_for_update(skip_locked=True)
        ).all()
        blocked: set[int] = set()
        for message, phone in rows:
            if message.conversation_id in blocked:
                continue  # keep replies in order: don't send 2 before 1
            try:
                message.provider_message_id = await provider.send_text(phone, message.text)
                message.status = "sent"
            except Exception:
                log.exception("send failed; will retry", extra={"message_id": message.id})
                blocked.add(message.conversation_id)
        session.commit()


def delete_person(engine: Engine, raw_phone: object) -> int:
    phone = normalize_phone(raw_phone)
    if not phone:
        log.warning("deletion request has no usable phone; nothing to match on")
        return 0
    with Session(engine) as session, session.begin():
        conv_id = session.scalar(select(m.Conversation.id).where(m.Conversation.phone == phone))
        if conv_id is None:
            return 0
        for model in (m.OutboxEvent, m.Message):
            session.execute(delete(model).where(model.conversation_id == conv_id))
        session.execute(delete(m.Conversation).where(m.Conversation.id == conv_id))
        return 1
