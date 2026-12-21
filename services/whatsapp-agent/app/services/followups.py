"""Nudges leads who stopped replying partway through the questions."""
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import models as m
from app.services.conversations import is_enabled
from app.services.flow import State, followup_message

# Hours of silence before each nudge. WhatsApp only allows free-form messages
# for 24 hours after the lead's last message, so nothing is sent beyond that.
DELAYS = (timedelta(hours=2), timedelta(hours=20))
WINDOW = timedelta(hours=24)
IST = timezone(timedelta(hours=5, minutes=30), "IST")
SEND_FROM_HOUR, SEND_UNTIL_HOUR = 9, 21
WAITING = (State.TRUCKS, State.TRACKING, State.TIMING, State.CALL)


def _queue(session: Session, conv: m.Conversation, count: int) -> None:
    session.add(m.Message(conversation_id=conv.id, direction="out", sender="followup",
                          text=followup_message(State(conv.state), conv.language), status="pending"))
    conv.followups_sent = count


def queue_due(engine: Engine, now: datetime | None = None, provider: str = "mock") -> int:
    now = now or utcnow()
    if not SEND_FROM_HOUR <= now.replace(tzinfo=UTC).astimezone(IST).hour < SEND_UNTIL_HOUR:
        return 0
    queued = 0
    with Session(engine) as session, session.begin():
        if not is_enabled(session):
            return 0
        waiting = session.scalars(
            select(m.Conversation)
            .where(
                m.Conversation.provider == provider,
                m.Conversation.state.in_(WAITING),
                m.Conversation.followups_sent < len(DELAYS),
                m.Conversation.last_inbound_at <= now - DELAYS[0],
                m.Conversation.last_inbound_at > now - WINDOW,
            )
            .with_for_update(skip_locked=True)
        )
        for conv in waiting:
            # If several delays passed while we could not send, send one nudge, not a burst.
            elapsed = sum(now - conv.last_inbound_at >= delay for delay in DELAYS)
            if elapsed > conv.followups_sent:
                _queue(session, conv, elapsed)
                queued += 1
    return queued


def queue_now(engine: Engine, conversation_id: int, provider: str = "mock") -> bool:
    """Queues the next nudge without waiting for its delay (demo only)."""
    with Session(engine) as session, session.begin():
        conv = session.get(m.Conversation, conversation_id, with_for_update=True)
        if (conv is None or conv.provider != provider or not is_enabled(session) or conv.state not in WAITING
                or conv.followups_sent >= len(DELAYS)
                or conv.last_inbound_at is None or conv.last_inbound_at <= utcnow() - WINDOW):
            return False
        _queue(session, conv, conv.followups_sent + 1)
        return True
