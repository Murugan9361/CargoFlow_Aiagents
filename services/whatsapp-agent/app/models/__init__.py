from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, TimestampMixin, utcnow

from app.db import Base


class Conversation(TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    # The lead's WhatsApp address: phone digits, or a business-scoped user id when Meta hides the number.
    phone: Mapped[str] = mapped_column(String(191), unique=True)
    # Which provider this chat belongs to. Only that provider may message it.
    provider: Mapped[str] = mapped_column(String(16), default="mock")
    name: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[str] = mapped_column(String(8), default="en")
    state: Mapped[str] = mapped_column(String(32), default="new", index=True)
    answers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_inbound_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    followups_sent: Mapped[int] = mapped_column(default=0)


class AgentSettings(Base):
    """A single row (id=1). No row means the defaults."""

    __tablename__ = "whatsapp_settings"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(default=True)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    sender: Mapped[str] = mapped_column(String(16))  # lead | agent | followup | human
    text: Mapped[str] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(191), unique=True)
    status: Mapped[str] = mapped_column(String(16))  # received | pending | sent | failed
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)


class OutboxEvent(Base):
    """Events are written in the same transaction as the state change, then published to Redis."""

    __tablename__ = "outbox_events"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(191), unique=True)
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), index=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)
