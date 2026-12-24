"""Tables owned by the Outreach Agent, in cargoflow_outreach.

One prospect gets at most one initial email (unique prospect_id + kind + attempt). Every status change is
written to `activities`, which is the prospect's history and the agent's audit log.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from cargoflow_shared.db import TABLE_ARGS, utcnow
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

TS = DateTime().with_variant(DATETIME(fsp=6), "mysql")


class IntakeStatus(StrEnum):
    VALID = "valid"  # passed validation, ready for an email draft
    INCOMPLETE = "incomplete"  # a required field is missing or invalid: needs a person
    DUPLICATE = "duplicate"  # same prospect as an earlier record: not processed
    FAILED = "failed"  # processing raised an error: needs a person


class ApprovalStatus(StrEnum):
    """Who may contact the lead. A lead the Research Agent submits waits here until a person approves it."""

    PENDING = "pending_approval"  # submitted by Research; nothing is drafted or sent until a person approves
    APPROVED = "approved"
    REJECTED = "rejected"


class ResponseStatus(StrEnum):
    NONE = "none"  # nothing sent yet, or sent and still inside the waiting window
    AWAITING = "awaiting_reply"
    REPLIED = "replied"  # a reply that the rules could not classify: needs a person
    INTERESTED = "interested"
    FOLLOW_UP_LATER = "follow_up_later"
    NOT_INTERESTED = "not_interested"
    NO_RESPONSE = "no_response"
    UNSUBSCRIBED = "unsubscribed"
    UPSET = "upset"  # an angry or upset reply: every automatic message stops and a person takes over


class Qualification(StrEnum):
    NOT_QUALIFIED = "not_qualified"
    QUALIFIED = "qualified"
    HANDED_OFF = "handed_off"
    HANDOFF_FAILED = "handoff_failed"
    DISQUALIFIED = "disqualified"


class EmailStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    SENDING = "sending"
    SMTP_ACCEPTED = "smtp_accepted"  # the SMTP server took it; delivery is not confirmed
    DELIVERY_CONFIRMED = "delivery_confirmed"  # only from a verified delivery event
    FAILED = "failed"
    UNCERTAIN = "uncertain"  # the connection dropped mid-send: a person must check before any retry
    BOUNCED = "bounced"
    REPLIED = "replied"
    UNSUBSCRIBED = "unsubscribed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


OPEN_EMAIL = (EmailStatus.DRAFT, EmailStatus.PENDING_APPROVAL, EmailStatus.APPROVED)
SENT_EMAIL = (
    EmailStatus.SMTP_ACCEPTED,
    EmailStatus.DELIVERY_CONFIRMED,
    EmailStatus.REPLIED,
    EmailStatus.BOUNCED,
    EmailStatus.UNSUBSCRIBED,
)


class EmailKind(StrEnum):
    INITIAL = "initial"
    FOLLOW_UP = "follow_up"  # only when the prospect asked to be contacted later
    REENGAGEMENT = "reengagement"
    MANUAL = "manual"  # a new email a person asked for in the chat, written from the earlier history


class Prospect(Base):
    __tablename__ = "prospects"
    __table_args__ = (
        Index("ix_prospects_sector_response", "sector", "response_status"),
        TABLE_ARGS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Identity from the Research Agent. Either may be missing for a manual intake.
    research_company_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    external_ref: Mapped[str | None] = mapped_column(String(64), unique=True)
    company_name: Mapped[str] = mapped_column(String(255))
    contact_name: Mapped[str | None] = mapped_column(String(255))
    contact_role: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255), index=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    website: Mapped[str | None] = mapped_column(String(255))
    sector: Mapped[str] = mapped_column(String(64), index=True, default="Unclassified")
    sector_source: Mapped[str] = mapped_column(String(16), default="unknown")  # research | inferred | unknown
    location: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    research_summary: Mapped[str | None] = mapped_column(Text)
    lead_source: Mapped[str] = mapped_column(String(64), default="research_agent")
    # Contact eligibility, as given by the source. None = not stated.
    email_permission: Mapped[bool | None] = mapped_column(Boolean)
    whatsapp_permission: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_note: Mapped[str | None] = mapped_column(String(255))
    raw_research: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # untouched source record
    # The proof the lead came from the Research Agent: event id, run, approver, time, idempotency key, evidence.
    # A lead without it is not genuine (app/services/origin.py); the service refuses to start while one exists.
    research_origin: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    # A submission from Research is "pending_approval" until a person approves it in the Outreach Agent (who and
    # when are kept here and in the activity log). A lead Research approved itself, and every lead that existed
    # before submissions, is "approved". Nothing is drafted, scheduled, routed or sent while it is not "approved".
    approval_status: Mapped[str] = mapped_column(String(24), index=True, default=ApprovalStatus.APPROVED,
                                                 server_default="approved")  # fmt: skip
    approved_by: Mapped[str | None] = mapped_column(String(100))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    submitted_by: Mapped[str | None] = mapped_column(String(100))
    submitted_at: Mapped[datetime | None] = mapped_column(TS)
    research_run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    run_title: Mapped[str | None] = mapped_column(String(255))  # "Hospitals in Madurai"

    intake_status: Mapped[str] = mapped_column(String(16), index=True, default=IntakeStatus.VALID)
    validation_errors: Mapped[list[str]] = mapped_column(JSON, default=list)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("prospects.id", ondelete="SET NULL"))
    response_status: Mapped[str] = mapped_column(String(24), index=True, default=ResponseStatus.NONE)
    qualification_status: Mapped[str] = mapped_column(
        String(24), index=True, default=Qualification.NOT_QUALIFIED
    )
    wants_whatsapp: Mapped[bool] = mapped_column(Boolean, default=False)

    follow_up_at: Mapped[datetime | None] = mapped_column(TS, index=True)
    reengage_attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_reengage_at: Mapped[datetime | None] = mapped_column(TS, index=True)
    last_activity_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    emails: Mapped[list["Email"]] = relationship(
        back_populates="prospect", order_by="Email.id", cascade="all, delete-orphan"
    )
    responses: Mapped[list["Response"]] = relationship(
        back_populates="prospect", order_by="Response.id", cascade="all, delete-orphan"
    )
    handoffs: Mapped[list["Handoff"]] = relationship(order_by="Handoff.id", cascade="all, delete-orphan")


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = (UniqueConstraint("prospect_id", "kind", "attempt"), TABLE_ARGS)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int] = mapped_column(ForeignKey("prospects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default=EmailKind.INITIAL)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    # What the writer produced, kept unchanged, and what a person approved.
    generated_subject: Mapped[str] = mapped_column(String(255))
    generated_body: Mapped[str] = mapped_column(Text)
    generated_by: Mapped[str] = mapped_column(String(32))  # template | <llm provider>
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), index=True, default=EmailStatus.PENDING_APPROVAL)
    # Stable across retries: the claim on this key is what stops a second send.
    send_key: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuid.uuid4()))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    attempted_at: Mapped[datetime | None] = mapped_column(TS)
    sent_at: Mapped[datetime | None] = mapped_column(TS, index=True)
    mode: Mapped[str | None] = mapped_column(String(16))  # smtp
    smtp_message_id: Mapped[str | None] = mapped_column(String(255))
    smtp_response: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)
    # CRM draft details: personalization_level, facts_used, review_note, check (ok | needs_review), problems.
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)
    prospect: Mapped[Prospect] = relationship(back_populates="emails")
    events: Mapped[list["EmailEvent"]] = relationship(order_by="EmailEvent.id", cascade="all, delete-orphan")


class EmailEvent(Base):
    """Something that verifiably happened to a sent email. Never written without a real source."""

    __tablename__ = "email_events"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(
        String(24)
    )  # smtp_accepted | failed | delivery_confirmed | bounced | replied
    source: Mapped[str] = mapped_column(String(32))  # smtp | manual | dsn
    detail: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Response(Base):
    """A real reply from the prospect, with how it was classified."""

    __tablename__ = "responses"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int] = mapped_column(ForeignKey("prospects.id", ondelete="CASCADE"), index=True)
    email_id: Mapped[int | None] = mapped_column(ForeignKey("emails.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32))  # manual | webhook | imap
    classification: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(255))
    classified_by: Mapped[str] = mapped_column(String(32))  # rules | <actor> when a person overrides
    follow_up_at: Mapped[datetime | None] = mapped_column(TS)
    wants_whatsapp: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    prospect: Mapped[Prospect] = relationship(back_populates="responses")


class Handoff(Base):
    """A prospect passed to another agent. One row per prospect and target."""

    __tablename__ = "handoffs"
    __table_args__ = (UniqueConstraint("prospect_id", "target"), TABLE_ARGS)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int] = mapped_column(ForeignKey("prospects.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(16))  # handoff | whatsapp
    # pending | sent | assigned | accepted | blocked | failed
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending")
    kit_handoff_id: Mapped[str | None] = mapped_column(String(36))
    trigger: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    detail: Mapped[str | None] = mapped_column(String(255))
    # Set when a person routed the lead here (a tab or the chat); that choice wins over the reply's route.
    requested_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class Unsubscribe(Base):
    """SHA-256 of an address that asked not to be emailed. Checked before every send, for every prospect."""

    __tablename__ = "unsubscribes"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hash: Mapped[str] = mapped_column(String(64), index=True)
    prospect_id: Mapped[int | None] = mapped_column(ForeignKey("prospects.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(64))  # reply | manual | deletion_request
    note: Mapped[str | None] = mapped_column(String(255))
    recorded_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    # Set only when the prospect independently gave renewed permission.
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    revoked_reason: Mapped[str | None] = mapped_column(String(255))


class Activity(Base):
    """Prospect history and audit log in one: who did what, when."""

    __tablename__ = "activities"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int | None] = mapped_column(
        ForeignKey("prospects.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)


class OutreachSettings(Base):
    """What an administrator can change at runtime. One row, id 1. Starts from the environment defaults."""

    __tablename__ = "outreach_settings"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reengagement_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    reengagement_interval_days: Mapped[int] = mapped_column(Integer, default=30)
    reengagement_max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    followup_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # The paced send queue: paused by a person, and the earliest time the next approved email may go out.
    sending_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    next_send_at: Mapped[datetime | None] = mapped_column(TS)
    # The mailbox reader (IMAP): when it last ran and what it found, shown on the Events page.
    imap_last_poll_at: Mapped[datetime | None] = mapped_column(TS)
    imap_last_result: Mapped[str | None] = mapped_column(String(255))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class OutboxEvent(Base):
    """Events are written here in the same transaction as the change, then published to Redis."""

    __tablename__ = "outbox_events"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(36), default=lambda: str(uuid.uuid4()))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(TS, index=True)


class OutreachChat(Base):
    """One chat in the Outreach page, owned by one signed-in person. History is kept per person and per chat."""

    __tablename__ = "outreach_chat_threads"
    __table_args__ = TABLE_ARGS
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(120), default="New chat")
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow, index=True)
    messages: Mapped[list["OutreachChatMessage"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan", order_by="OutreachChatMessage.id"
    )


class OutreachChatMessage(Base):
    """A message in a chat: the person's text (with the tab and rows on screen), or the assistant's reply with
    its cards (lead list, draft preview, batch summary, send status, confirmation)."""

    __tablename__ = "outreach_chat_messages"
    __table_args__ = TABLE_ARGS
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[str] = mapped_column(ForeignKey("outreach_chat_threads.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    text: Mapped[str] = mapped_column(Text)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cards: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    thread: Mapped[OutreachChat] = relationship(back_populates="messages")


class OutreachChatCall(Base):
    """The audit log of the chat: every tool it used, with who, the arguments, the result and when. A tool that
    changes data is stored as `proposed` first and runs only when the same person clicks Confirm."""

    __tablename__ = "outreach_chat_tool_calls"
    __table_args__ = TABLE_ARGS
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id: Mapped[str] = mapped_column(ForeignKey("outreach_chat_threads.id", ondelete="CASCADE"), index=True)
    user: Mapped[str] = mapped_column(String(64), index=True)
    tool: Mapped[str] = mapped_column(String(48), index=True)
    args: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    preview: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # done (a read) | proposed -> running -> done | failed; or cancelled, expired
    status: Mapped[str] = mapped_column(String(16), index=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
