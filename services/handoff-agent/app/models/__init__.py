from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, utcnow

from app.db import Base


class Assignment(Base):
    """One row per lead, ever. The unique lead_id is what stops a lead being assigned twice."""

    __tablename__ = "assignments"
    __table_args__ = (UniqueConstraint("lead_id", name="uq_assignments_lead"), TABLE_ARGS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(String(64), nullable=False)
    team: Mapped[str] = mapped_column(String(20), nullable=False)  # chennai | national
    owner: Mapped[str | None] = mapped_column(String(100))  # None = waiting in the team queue
    # assigned -> picked_up, or assigned -> escalated -> picked_up
    status: Mapped[str] = mapped_column(String(12), nullable=False, index=True, default="assigned")
    brief: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    lead_message: Mapped[str] = mapped_column(String(600), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    escalate_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    demo_start: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    demo_end: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    slack_alerts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    handoff_id: Mapped[str | None] = mapped_column(String(64))  # the pass that brought the lead, if any
    correlation_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow, nullable=False)
    picked_up_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    escalated_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
