"""Replies typed by a salesperson."""
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import models as m
from app.services.flow import State
from app.services.followups import WINDOW


class NotFound(Exception):
    pass


class NotAllowed(Exception):
    pass


def reply(
    engine: Engine, conversation_id: int, text: str, provider: str = "mock", now: datetime | None = None
) -> None:
    now = now or utcnow()
    with Session(engine) as session, session.begin():
        conv = session.get(m.Conversation, conversation_id, with_for_update=True)
        if conv is None:
            raise NotFound
        if conv.provider != provider:
            raise NotAllowed(f"This is a {conv.provider} chat, but the agent is connected to {provider}.")
        if conv.state == State.OPTED_OUT:
            raise NotAllowed("This lead opted out. They must send START before we can message them.")
        if conv.last_inbound_at is None or conv.last_inbound_at <= now - WINDOW:
            raise NotAllowed("The lead has not written in the last 24 hours. "
                             "WhatsApp only allows an approved template message now.")
        conv.state = State.HANDED_OFF
        session.add(m.Message(conversation_id=conv.id, direction="out", sender="human",
                              text=text, status="pending"))
