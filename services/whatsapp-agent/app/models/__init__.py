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
    # Source, campaign, contact details, intent and consent. None for chats that started before this.
    lead: Mapped[dict[str, Any] | None] = mapped_column(JSON)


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


class Lead(TimestampMixin, Base):
    """One record per phone number, however many agents found the person."""

    __tablename__ = "leads"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(32), unique=True)
    lead_id: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(255))
    campaign_name: Mapped[str | None] = mapped_column(String(255), index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(64))
    original_source: Mapped[str] = mapped_column(String(64))
    sources: Mapped[list[str]] = mapped_column(JSON, default=list)
    context: Mapped[str | None] = mapped_column(Text)
    product_interest: Mapped[str | None] = mapped_column(String(255))
    requirements: Mapped[str | None] = mapped_column(Text)
    budget: Mapped[str | None] = mapped_column(String(128))
    timeline: Mapped[str | None] = mapped_column(String(128))
    location: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[str | None] = mapped_column(String(8))
    consent: Mapped[bool | None] = mapped_column()  # None: nobody has said
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # per source: ad and outreach fields
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # anything not listed above


class LeadInput(Base):
    """Exactly what an agent sent, each time: the campaign history and the integration log."""

    __tablename__ = "lead_inputs"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_record_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    campaign_name: Mapped[str | None] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    duplicate: Mapped[bool] = mapped_column()
    intro_queued: Mapped[bool] = mapped_column()
    received_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow)


class Faq(TimestampMixin, Base):
    """The agent answers from these only once a person has approved them."""

    __tablename__ = "faqs"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(String(500))
    answer: Mapped[str] = mapped_column(Text)
    approved: Mapped[bool] = mapped_column(default=False)


class FirstMessage(Base):
    """The owner's approved opening message. No row means the built-in greeting."""

    __tablename__ = "first_messages"
    __table_args__ = TABLE_ARGS

    language: Mapped[str] = mapped_column(String(8), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
