"""Numbers for the dashboard."""
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import models as m
from app.services.flow import State
from app.services.followups import WAITING


class Stats(BaseModel):
    messages_sent_7d: int
    followups_sent_7d: int
    active_chats: int
    response_rate: int | None  # % of leads who wrote again after our first reply
    calls_requested: int
    handoffs: int
    opt_outs: int
    by_state: dict[str, int]
    by_language: dict[str, int]


def compute(session: Session) -> Stats:
    def grouped(column: Any) -> dict[str, int]:
        return dict(session.execute(select(column, func.count()).group_by(column)).all())

    since = utcnow() - timedelta(days=7)
    sent = dict(session.execute(
        select(m.Message.sender, func.count())
        .where(m.Message.direction == "out", m.Message.status == "sent", m.Message.created_at >= since)
        .group_by(m.Message.sender)
    ).all())
    inbound = session.scalars(
        select(func.count()).where(m.Message.direction == "in").group_by(m.Message.conversation_id)
    ).all()
    by_state = grouped(m.Conversation.state)
    return Stats(
        messages_sent_7d=sum(sent.values()),
        followups_sent_7d=sent.get("followup", 0),
        active_chats=sum(by_state.get(s, 0) for s in WAITING),
        response_rate=round(100 * sum(n > 1 for n in inbound) / len(inbound)) if inbound else None,
        calls_requested=by_state.get(State.CALL_REQUESTED, 0),
        handoffs=by_state.get(State.HANDED_OFF, 0),
        opt_outs=by_state.get(State.OPTED_OUT, 0),
        by_state=by_state,
        by_language=grouped(m.Conversation.language),
    )
