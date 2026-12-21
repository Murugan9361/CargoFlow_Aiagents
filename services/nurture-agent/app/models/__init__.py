from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, utcnow

from app.db import Base


class NurtureLead(Base):
    """One row per lead being nurtured. Unknown consent is never a yes."""

    __tablename__ = "nurture_leads"
    __table_args__ = (UniqueConstraint("lead_id", name="uq_nurture_lead"), TABLE_ARGS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False)
    company: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    contact: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    track: Mapped[str] = mapped_column(String(10), nullable=False, default="normal")  # normal | long
    step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_send_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    status: Mapped[str] = mapped_column(String(12), nullable=False, index=True, default="active")
    consent: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_reply: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False, default=utcnow)


class NurtureMessage(Base):
    __tablename__ = "nurture_messages"
    __table_args__ = (TABLE_ARGS,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    work_item_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="draft")  # draft approved rejected sent
    scheduled_for: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    sent_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False, default=utcnow)


class NurtureOptOut(Base):
    __tablename__ = "nurture_optouts"
    __table_args__ = (UniqueConstraint("lead_id", name="uq_nurture_optout_lead"), TABLE_ARGS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False, default=utcnow)


class NurtureReply(Base):
    __tablename__ = "nurture_replies"
    __table_args__ = (TABLE_ARGS,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    routed_to: Mapped[str] = mapped_column(String(20), nullable=False, default="")  # qualifier | handoff | opt_out
    trigger: Mapped[str | None] = mapped_column(String(30))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False, default=utcnow)
