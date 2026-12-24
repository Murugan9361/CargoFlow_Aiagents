"""The tables this service owns, all in cargoflow_research."""
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, Double, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, utcnow

from app.db import Base

TS = DATETIME(fsp=6)


def company_fk(**kw: Any) -> Mapped[int]:
    return mapped_column(ForeignKey("companies_found.id", ondelete="CASCADE"), nullable=False, **kw)


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(20))
    # "weekly:2026-W51" for scheduled runs, so a week can only run once. NULL for manual runs.
    trigger_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="running")
    adapter_mode: Mapped[str] = mapped_column(String(10))
    alert: Mapped[str | None] = mapped_column(Text)
    # What was asked for: kind, city, area, radius, count. NULL for the logistics search and old runs.
    query: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # The step a search is on, or stopped on. NULL for the logistics search and runs from before 0009.
    stage: Mapped[str | None] = mapped_column(String(16))
    # What became of everything the search found. NULL for runs from before 0010.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # The chat session that started the run: one run per session, and the session's messages are its chat.
    session_id: Mapped[str | None] = mapped_column(String(36), index=True)
    # Where the run is in "collect, wait for approval, send": collecting, awaiting_approval, approved, sending,
    # sent, nothing_to_send, failed or cancelled. Stored, so a reload or a restart finds the run where it was.
    flow_state: Mapped[str | None] = mapped_column(String(24), index=True)
    flow_note: Mapped[str | None] = mapped_column(Text)  # one plain sentence: why nothing is waiting, or what was sent
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    sent_at: Mapped[datetime | None] = mapped_column(TS)
    started_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class CompanyFound(Base):
    __tablename__ = "companies_found"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"))
    source: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(64), index=True)
    domain: Mapped[str | None] = mapped_column(String(255))
    gst_number: Mapped[str | None] = mapped_column(String(32))
    phone: Mapped[str | None] = mapped_column(String(32))
    found_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)
    # Progress through the pipeline. NULL for duplicates and for rows from before migration 0003.
    state: Mapped[str | None] = mapped_column(String(16), index=True)  # pending, succeeded, failed
    stage: Mapped[str | None] = mapped_column(String(16))  # last step saved: found, enriched, contacts
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    # Provider data that has no column of its own but is needed to resume (job posts, news).
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class CompanyEnrichment(Base):
    __tablename__ = "company_enrichment"
    __table_args__ = TABLE_ARGS
    company_id: Mapped[int] = company_fk(primary_key=True, autoincrement=False)
    city: Mapped[str | None] = mapped_column(String(64))
    branches: Mapped[int | None] = mapped_column(Integer)
    staff_size: Mapped[int | None] = mapped_column(Integer)
    business_type: Mapped[str | None] = mapped_column(String(32))
    website: Mapped[str | None] = mapped_column(String(255))
    enriched_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class DecisionMaker(Base):
    __tablename__ = "decision_makers"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = company_fk(index=True)
    name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255))
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(20))
    sourced_on: Mapped[date] = mapped_column(Date)


class BuyingSignal(Base):
    __tablename__ = "buying_signals"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = company_fk(index=True)
    kind: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20))


class DuplicateMatch(Base):
    __tablename__ = "duplicate_matches"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = company_fk(index=True)
    matched_company_id: Mapped[int] = company_fk()
    matched_on: Mapped[str] = mapped_column(String(20))


class CreditUsage(Base):
    __tablename__ = "credit_usage"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"))
    provider: Mapped[str] = mapped_column(String(20), index=True)
    operation: Mapped[str] = mapped_column(String(20))
    credits: Mapped[int] = mapped_column(Integer)
    is_mock: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class ResearchResult(Base):
    __tablename__ = "research_results"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = company_fk(unique=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"))
    status: Mapped[str] = mapped_column(String(32), index=True)
    fit: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    published_at: Mapped[datetime | None] = mapped_column(TS)
    # NULL until a person decides: "approved" or "rejected". Only approved results reach Outreach.
    review_status: Mapped[str | None] = mapped_column(String(16))
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class ResearchCandidate(Base):
    """Every website a search offered, and what became of it. The one record the stages hand over through:
    a stage reads rows of its run from here and writes its result back. `status` is found (not decided yet),
    dropped (with `drop_reason`, at `stage`) or saved (a row in companies_found, `company_id`)."""

    __tablename__ = "research_candidates"
    __table_args__ = (Index("ix_research_candidates_run", "run_id", "status"), TABLE_ARGS)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"))
    url: Mapped[str | None] = mapped_column(String(512))
    domain: Mapped[str | None] = mapped_column(String(255))
    name: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str | None] = mapped_column(String(64))
    stage: Mapped[str] = mapped_column(String(16), default="discover")
    status: Mapped[str] = mapped_column(String(16), default="found")
    drop_reason: Mapped[str | None] = mapped_column(String(200))
    company_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
