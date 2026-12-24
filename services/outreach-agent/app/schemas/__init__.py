"""API shapes. Nothing here ever carries an SMTP secret, a send key or an opt-out hash."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.intake import ProspectIn

Confirm = Literal[True]


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    type: str
    source: str
    detail: str | None
    occurred_at: datetime


class EmailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    prospect_id: int
    kind: str
    attempt: int
    generated_subject: str
    generated_body: str
    generated_by: str
    subject: str
    body: str
    edited: bool
    status: str
    approved_by: str | None
    approved_at: datetime | None
    attempted_at: datetime | None
    sent_at: datetime | None
    mode: str | None
    smtp_message_id: str | None
    smtp_response: str | None
    error: str | None
    created_at: datetime
    events: list[EventOut] = []


class ResponseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email_id: int | None
    text: str
    source: str
    classification: str
    reason: str
    classified_by: str
    follow_up_at: datetime | None
    wants_whatsapp: bool
    received_at: datetime


class HandoffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    prospect_id: int
    target: str
    status: str
    trigger: str | None
    detail: str | None
    summary: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    prospect_id: int | None
    actor: str
    action: str
    detail: dict[str, Any]
    created_at: datetime


class LeadDetail(BaseModel):
    """Everything about one lead, for the side panel on the Leads tab."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    research_company_id: int | None
    external_ref: str | None
    company_name: str
    contact_name: str | None
    contact_role: str | None
    email: str | None
    phone: str | None
    website: str | None
    sector: str
    sector_source: str
    location: str | None
    description: str | None
    research_summary: str | None
    lead_source: str
    email_permission: bool | None
    whatsapp_permission: bool
    consent_note: str | None
    raw_research: dict[str, Any]
    approval_status: str = "approved"  # pending_approval | approved | rejected
    approved_by: str | None = None
    approved_at: datetime | None = None
    submitted_by: str | None = None
    submitted_at: datetime | None = None
    research_run_id: int | None = None
    run_title: str | None = None
    intake_status: str
    validation_errors: list[str]
    duplicate_of_id: int | None
    response_status: str
    qualification_status: str
    wants_whatsapp: bool
    follow_up_at: datetime | None
    reengage_attempts: int
    next_reengage_at: datetime | None
    last_activity_at: datetime
    created_at: datetime
    emails: list[EmailOut]
    responses: list[ResponseOut]
    handoffs: list[HandoffOut]
    activities: list[ActivityOut] = []
    stage: str = "leads"
    customer: str | None = None
    upset: bool = False
    research_origin: dict[str, Any] | None = None  # the proof it came from the Research Agent
    origin_line: str | None = None  # "From Research run 73, approved by admin on 23 Dec"
    suppressed: bool = False
    blockers: list[str] = []
    reengagement_blockers: list[str] = []


class Action(BaseModel):
    """Every change needs `confirm: true`: the page or the chat asked the person first."""

    confirm: Confirm
    # Shown in the audit log next to "owner": the signed-in person's label from the page.
    actor: str | None = Field(None, max_length=48)


Classification = Literal["interested", "follow_up_later", "not_interested", "unsubscribed", "replied", "upset"]


class ResolveIn(Action):
    action: Literal["retry", "mark_sent", "cancel"]


class EventIn(Action):
    type: Literal["delivery_confirmed", "bounced"]
    source: Literal["dsn", "provider_report", "mailbox_check"]
    evidence: str = Field(min_length=5, max_length=2000, description="What proves it, e.g. the DSN text.")


class ResponseIn(Action):
    text: str = Field(min_length=1, max_length=20000)
    received_at: datetime | None = None
    classification: Classification | None = None
    follow_up_at: datetime | None = None


class ReclassifyIn(Action):
    classification: Classification
    follow_up_at: datetime | None = None


class SuppressLeadIn(Action):
    note: str | None = Field(None, max_length=255)


class ReactivateIn(Action):
    permission_evidence: str = Field(
        min_length=10, max_length=255, description="How the lead independently gave renewed permission."
    )


class EligibilityIn(Action):
    email_permission: bool | None = None
    whatsapp_permission: bool | None = None
    consent_note: str | None = Field(None, max_length=255)


class NoteIn(Action):
    text: str = Field(min_length=1, max_length=2000)


class SubmissionApproveIn(Action):
    """Approve the pending leads of a Research run: all of them, or only `lead_ids`."""

    lead_ids: list[int] | None = Field(None, max_length=500)


class SubmissionRejectIn(Action):
    lead_ids: list[int] | None = Field(None, max_length=500)
    reason: str | None = Field(None, max_length=255)


class FixIn(Action, ProspectIn):
    """Fields a person may correct on an incomplete record. The original research data is kept as it was."""

    company_name: str | None = None  # type: ignore[assignment]
