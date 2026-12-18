"""The tables every agent service owns, in its own database.

make_agent_models(Base) binds them to a service's own declarative Base, so each service keeps
its own MetaData and its own migrations (see migration.py).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, utcnow

TS = DATETIME(fsp=6)


@dataclass(frozen=True)
class KitModels:
    AgentSettings: type
    AgentSecret: type
    ContextVersion: type
    ChatSession: type
    ChatMessage: type
    HandoffLog: type
    InboxItem: type
    LlmUsage: type
    AuditLog: type
    WorkItem: type

    def tables(self) -> list[Any]:
        return [m.__table__ for m in vars(self).values()]


@cache
def make_agent_models(Base: type) -> KitModels:  # noqa: N803
    class AgentSettings(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "agent_settings"
        __table_args__ = TABLE_ARGS
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        provider: Mapped[str] = mapped_column(String(20), nullable=False)
        model: Mapped[str] = mapped_column(String(100), nullable=False)
        max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=2048)
        daily_spend_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
        daily_token_cap: Mapped[int | None] = mapped_column(Integer)
        use_shared_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
        enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
        paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
        paused_reason: Mapped[str | None] = mapped_column(String(200))
        paused_on: Mapped[date | None] = mapped_column(Date)
        edge_modes: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
        updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow, nullable=False)

    class AgentSecret(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "agent_secrets"
        __table_args__ = (UniqueConstraint("slot", name="uq_agent_secrets_slot"), TABLE_ARGS)
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        slot: Mapped[str] = mapped_column(String(10), nullable=False)  # 'agent' or 'shared'
        provider: Mapped[str] = mapped_column(String(20), nullable=False)
        ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
        last4: Mapped[str] = mapped_column(String(4), nullable=False)
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        rotated_at: Mapped[datetime | None] = mapped_column(TS)

    class ContextVersion(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "agent_context_versions"
        __table_args__ = (UniqueConstraint("version", name="uq_context_version"), TABLE_ARGS)
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        version: Mapped[int] = mapped_column(Integer, nullable=False)
        status: Mapped[str] = mapped_column(String(10), nullable=False)  # draft, published, archived
        content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
        note: Mapped[str | None] = mapped_column(String(300))
        created_by: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        published_at: Mapped[datetime | None] = mapped_column(TS)

    class ChatSession(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "chat_sessions"
        __table_args__ = TABLE_ARGS
        id: Mapped[str] = mapped_column(String(36), primary_key=True)
        title: Mapped[str] = mapped_column(String(200), nullable=False)
        lead_id: Mapped[str | None] = mapped_column(String(64), index=True)
        use_draft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
        unanswered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow, nullable=False)

    class ChatMessage(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "chat_messages"
        __table_args__ = (Index("ix_chat_messages_session", "session_id", "id"), TABLE_ARGS)
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        session_id: Mapped[str] = mapped_column(
            String(36), ForeignKey("chat_sessions.id", ondelete="CASCADE")
        )
        role: Mapped[str] = mapped_column(String(10), nullable=False)
        content: Mapped[str] = mapped_column(Text, nullable=False)
        result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
        meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)
        correlation_id: Mapped[str | None] = mapped_column(String(128))
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)

    class HandoffLog(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "handoff_log"
        __table_args__ = TABLE_ARGS
        id: Mapped[str] = mapped_column(String(36), primary_key=True)
        lead_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
        from_agent: Mapped[str] = mapped_column(String(30), nullable=False)
        to_target: Mapped[str] = mapped_column(String(30), nullable=False)
        kind: Mapped[str] = mapped_column(String(12), nullable=False)
        mode: Mapped[str] = mapped_column(String(16), nullable=False)
        # pending_approval, pending_delivery (could not publish yet), sent, rejected
        status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
        reason: Mapped[str] = mapped_column(Text, nullable=False)
        trigger: Mapped[str | None] = mapped_column(String(30))
        payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
        session_id: Mapped[str | None] = mapped_column(String(36))
        correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
        decided_by: Mapped[str | None] = mapped_column(String(100))
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        decided_at: Mapped[datetime | None] = mapped_column(TS)

    class InboxItem(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "inbox_items"
        __table_args__ = (UniqueConstraint("handoff_id", name="uq_inbox_handoff"), TABLE_ARGS)
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        handoff_id: Mapped[str] = mapped_column(String(36), nullable=False)
        lead_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
        from_agent: Mapped[str] = mapped_column(String(30), nullable=False)
        kind: Mapped[str] = mapped_column(String(12), nullable=False)
        reason: Mapped[str] = mapped_column(Text, nullable=False)
        trigger: Mapped[str | None] = mapped_column(String(30))
        payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
        correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
        status: Mapped[str] = mapped_column(String(12), nullable=False, default="waiting", index=True)
        received_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        processed_at: Mapped[datetime | None] = mapped_column(TS)

    class LlmUsage(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "llm_usage"
        __table_args__ = TABLE_ARGS
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        day: Mapped[date] = mapped_column(Date, index=True, nullable=False)  # the IST date
        provider: Mapped[str] = mapped_column(String(20), nullable=False)
        model: Mapped[str] = mapped_column(String(100), nullable=False)
        input_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
        output_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
        cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
        mock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
        session_id: Mapped[str | None] = mapped_column(String(36))
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)

    class AuditLog(Base):  # type: ignore[misc, valid-type]
        __tablename__ = "audit_log"
        __table_args__ = TABLE_ARGS
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        actor: Mapped[str] = mapped_column(String(100), nullable=False)
        action: Mapped[str] = mapped_column(String(60), nullable=False)
        detail: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
        correlation_id: Mapped[str | None] = mapped_column(String(128))
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)

    class WorkItem(Base):  # type: ignore[misc, valid-type]
        """What an agent made from chat: a draft, a score, a brief or a report. Nothing here is ever sent."""

        __tablename__ = "work_items"
        __table_args__ = TABLE_ARGS
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        kind: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
        title: Mapped[str] = mapped_column(String(200), nullable=False)
        lead_id: Mapped[str | None] = mapped_column(String(64), index=True)
        content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
        # draft (waits for a person), approved, rejected, done (needs no approval, e.g. a score)
        status: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
        session_id: Mapped[str | None] = mapped_column(String(36))
        correlation_id: Mapped[str | None] = mapped_column(String(128))
        decided_by: Mapped[str | None] = mapped_column(String(100))
        created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, nullable=False)
        decided_at: Mapped[datetime | None] = mapped_column(TS)

    return KitModels(
        AgentSettings, AgentSecret, ContextVersion, ChatSession, ChatMessage, HandoffLog, InboxItem, LlmUsage,
        AuditLog, WorkItem,
    )
