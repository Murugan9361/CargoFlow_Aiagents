from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, utcnow

from app.db import Base


class Call(Base):
    """One row per lead in the calling queue. The unique lead_id means a lead is queued once."""

    __tablename__ = "calls"
    __table_args__ = (UniqueConstraint("lead_id", name="uq_calls_lead"), TABLE_ARGS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False)
    company: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    contact: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    # What is on record. None means unknown, and unknown is never a yes.
    consent: Mapped[bool | None] = mapped_column(Boolean)
    asked_for_call: Mapped[bool | None] = mapped_column(Boolean)
    dnd: Mapped[bool | None] = mapped_column(Boolean)
    permission_reason: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # queued, blocked, no_answer, callback, connected, escalated, wrong_number, routed
    status: Mapped[str] = mapped_column(String(14), nullable=False, index=True, default="queued")
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    chat_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    outcome: Mapped[str | None] = mapped_column(String(14))
    call_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    callback_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    calendar: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Lead details, from the WhatsApp Agent's hand-over or typed in. Empty means not known.
    role: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    city: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    industry: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    staff: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    pain: Mapped[str] = mapped_column(Text, nullable=False, default="")
    consent_note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # What was said on the call: [{"who": "ai" | "lead", "text": "..."}]. Deleted on request.
    transcript: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)
    demo_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    demo_owner: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    first_called_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    retry_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    routed_to: Mapped[str | None] = mapped_column(String(20))
    handoff_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow, nullable=False)
    called_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class CallScriptRow(Base):
    """A call script with a draft and a published copy. Publishing keeps the old copy so it can be rolled back."""

    __tablename__ = "call_scripts"
    __table_args__ = (UniqueConstraint("key", name="uq_call_scripts_key"), TABLE_ARGS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)  # the draft being edited
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # draft version
    published_body: Mapped[str | None] = mapped_column(Text)
    published_version: Mapped[int | None] = mapped_column(Integer)
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow, nullable=False)


class CallSetting(Base):
    __tablename__ = "calling_settings"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    auto_call: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
