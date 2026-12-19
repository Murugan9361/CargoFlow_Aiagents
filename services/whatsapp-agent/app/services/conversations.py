"""Applies an incoming message to the database: store it, advance the flow, queue replies and events."""
import logging
import re
import uuid
from datetime import timedelta

from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError
from cargoflow_shared.db import utcnow
from cargoflow_shared.events.models import EventType

from app import models as m
from app.adapters import WhatsAppProvider
from app.kit import kit
from app.services.flow import State, Turn, detect_language, is_opt_out, next_turn, unsupported_turn

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 6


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


def _record(
    engine: Engine, phone: str, name: str | None, text: str, message_id: str, provider: str, supported: bool
) -> int:
    with Session(engine) as session, session.begin():
        conv = session.scalar(select(m.Conversation).where(m.Conversation.phone == phone).with_for_update())
        if conv is not None and conv.provider != provider:
            # A demo or sample chat happens to use this number. It must not leak into a real one.
            _delete(session, conv.id)
            conv = None
        if conv is None:
            conv = m.Conversation(phone=phone, provider=provider, name=name, language="en",
                                  state=State.NEW, answers={})
            session.add(conv)
            session.flush()
        if session.scalar(select(m.Message.id).where(m.Message.provider_message_id == message_id)):
            return conv.id  # webhook redelivery: already applied

        conv.name = name or conv.name
        conv.language = detect_language(text, conv.language)
        conv.last_inbound_at = utcnow()
        conv.followups_sent = 99 if (conv.lead or {}).get("followup_consent") is False else 0
        incoming = m.Message(
            conversation_id=conv.id, direction="in", sender="lead", text=text, provider_message_id=message_id, status="received"
        )
        session.add(incoming)
        session.flush()

        if not is_enabled(session) and not is_opt_out(text):
            return conv.id  # switched off: keep the message, say nothing

        before = State(conv.state)
        # Opt-out and hand-overs are decided by the rules; everything else goes to the AI if a key is saved.
        if supported and before not in (State.OPTED_OUT, State.HANDED_OFF):
            scripted = next_turn(before, text, conv.language, conv.name)
            if (scripted.state != State.OPTED_OUT and scripted.handoff_reason in (None, "question")
                    and kit.resolve_key(session)[0] is not None):
                incoming.status = "queued"
                return conv.id
        turn = next_turn(before, text, conv.language, conv.name) if supported else unsupported_turn(before, conv.language)
        act(session, conv, before, turn, incoming.id, text)
        return conv.id


def act(session: Session, conv: m.Conversation, before: State, turn: Turn, incoming_id: int, text: str) -> None:
    """Saves what a turn changes: state, answers, replies and any request for a call or a person."""
    conv.state = turn.state
    if (conv.lead or {}).get("followup_consent") is False:
        conv.followups_sent = 99  # they asked not to be nudged
    if before == State.OPTED_OUT and turn.state == State.TRUCKS:
        conv.answers = {}
    if turn.answer:
        conv.answers = {**conv.answers, turn.answer[0]: turn.answer[1]}
    for reply in turn.replies:
        session.add(m.Message(conversation_id=conv.id, direction="out", sender="agent",
                              text=reply, status="pending"))

    event = None
    callable_number = normalize_phone(conv.phone) == conv.phone
    if turn.state == State.CALL_REQUESTED and before != State.CALL_REQUESTED:
        if callable_number:
            event = (EventType.CALL_REQUESTED, {})
        else:
            event = (EventType.HANDOFF_REQUESTED, {"reason": "call_wanted_but_no_phone_number"})
    elif turn.handoff_reason:
        event = (EventType.HANDOFF_REQUESTED, {"reason": turn.handoff_reason, "last_message": text})
    if event:
        session.add(m.OutboxEvent(
            conversation_id=conv.id,
            type=event[0],
            payload={"phone": conv.phone if callable_number else None, "whatsapp_id": conv.phone,
                     "lead_id": (conv.lead or {}).get("lead_id"), "lead": conv.lead or {}, "name": conv.name, "language": conv.language,
                     "answers": conv.answers, "channel": "whatsapp", **event[1]},
            idempotency_key=f"whatsapp:{event[0]}:{conv.id}:{incoming_id}",
        ))


def receive(
    engine: Engine,
    phone: str,
    name: str | None,
    text: str,
    message_id: str | None,
    provider: str = "mock",
    supported: bool = True,
) -> int:
    message_id = message_id or f"local-{uuid.uuid4().hex}"
    try:
        return _record(engine, phone, name, text, message_id, provider, supported)
    except IntegrityError:
        # Two first messages from the same number raced; the retry sees the other one's row.
        return _record(engine, phone, name, text, message_id, provider, supported)


def mark_failed(engine: Engine, provider_message_id: str) -> None:
    """Meta accepts a message first and reports a delivery failure later."""
    with Session(engine) as session, session.begin():
        message = session.scalar(select(m.Message).where(
            m.Message.provider_message_id == provider_message_id, m.Message.direction == "out"))
        if message:
            message.status = "failed"


async def send_pending(engine: Engine, provider: WhatsAppProvider) -> None:
    with Session(engine) as session:
        rows = session.execute(
            select(m.Message, m.Conversation.phone, m.Conversation.state)
            .join(m.Conversation, m.Conversation.id == m.Message.conversation_id)
            .where(m.Message.status == "pending", m.Conversation.provider == provider.name)
            .order_by(m.Message.id)
            .with_for_update(skip_locked=True)
        ).all()
        blocked: set[int] = set()
        for message, phone, state in rows:
            if message.conversation_id in blocked:
                continue  # keep replies in order: don't send 2 before 1
            if state == State.OPTED_OUT and message.sender != "agent":
                message.status = "failed"  # they opted out while this was waiting
                continue
            if message.next_attempt_at and message.next_attempt_at > utcnow():
                blocked.add(message.conversation_id)
                continue
            try:
                message.provider_message_id = await provider.send_text(phone, message.text)
                message.status = "sent"
            except Exception as exc:
                message.attempts += 1
                permanent = isinstance(exc, AdapterError) and not isinstance(exc, RetryableAdapterError)
                if permanent or message.attempts >= MAX_ATTEMPTS:
                    message.status = "failed"
                    log.error("send failed for good: %s", exc, extra={"message_id": message.id})
                else:
                    message.next_attempt_at = utcnow() + timedelta(seconds=15 * 3 ** (message.attempts - 1))
                    blocked.add(message.conversation_id)
                    log.warning("send failed; will retry: %s", exc, extra={"message_id": message.id})
        session.commit()


def _delete(session: Session, conversation_id: int) -> None:
    for model in (m.OutboxEvent, m.Message):
        session.execute(delete(model).where(model.conversation_id == conversation_id))
    session.execute(delete(m.Conversation).where(m.Conversation.id == conversation_id))


def delete_person(engine: Engine, raw_phone: object) -> int:
    phone = normalize_phone(raw_phone)
    if not phone:
        log.warning("deletion request has no usable phone; nothing to match on")
        return 0
    with Session(engine) as session, session.begin():
        # The lead record and everything the other agents sent about this person go too.
        records = session.scalars(select(m.Lead.id).where(m.Lead.phone == phone)).all()
        if records:
            session.execute(delete(m.LeadInput).where(m.LeadInput.lead_record_id.in_(records)))
            session.execute(delete(m.Lead).where(m.Lead.id.in_(records)))
        conv_id = session.scalar(select(m.Conversation.id).where(m.Conversation.phone == phone))
        if conv_id is None:
            return 1 if records else 0
        _delete(session, conv_id)
        return 1
