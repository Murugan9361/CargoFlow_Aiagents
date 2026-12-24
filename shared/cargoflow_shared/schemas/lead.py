"""The lead the Research Agent sends to the Outreach Agent. Defined once, used by both services."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LeadSource(BaseModel):
    url: str
    fetched_at: datetime | None = None


class LeadEmail(BaseModel):
    value: str
    kind: str = "role"  # "role" (info@, admissions@) or "general" (another mailbox the organisation publishes)
    evidence: dict | None = None  # source_url, source_type, fetched_at, snippet, method


class LeadPhone(BaseModel):
    value: str
    evidence: dict | None = None


class LeadPayload(BaseModel):
    """One approved, verified organisation. Every contact field was read from the organisation's own
    website: `sources` says which page and when. Nothing here comes from a model's memory."""

    model_config = ConfigDict(extra="forbid")

    organisation: str = Field(min_length=1, max_length=255)
    organisation_type: str | None = None
    place: str | None = None
    city: str | None = None
    address: str | None = None
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    # Every public contact found, each with the page, time and exact words it was read from.
    emails: list[LeadEmail] = Field(default_factory=list)
    phones: list[LeadPhone] = Field(default_factory=list)
    # Only if a page states the role; never guessed.
    contact_role: str | None = None
    sources: list[LeadSource] = Field(min_length=1)
    # "primary": the contact was read from the organisation's own website. A lead whose contact is known only from
    # a directory or another secondary source is never sent.
    source_type: str = "primary"
    # Two-letter country code of the organisation, and how it is known ("its own website", "its web address" or
    # "the country that was searched"). None when no source shows it.
    country: str | None = Field(default=None, min_length=2, max_length=2)
    country_basis: str | None = None
    # A reminder of the rules of that country for whoever contacts the lead. Guidance, not legal advice.
    compliance_note: str | None = None
    verified: bool
    run_id: int
    # "approved": a person approved this row in the Research Agent (approved_by, approved_at).
    # "pending_approval": the person chose to approve in the Outreach Agent: the row is sent as a submission
    # (submitted_by, submitted_at) and nothing is drafted or sent for it until it is approved there.
    approval_status: Literal["approved", "pending_approval"] = "approved"
    approved_by: str | None = None
    approved_at: datetime | None = None
    submitted_by: str | None = None
    submitted_at: datetime | None = None
    # What the Research run was asked, as its own title ("Hospitals in Madurai"): Outreach groups its batches by it.
    run_title: str | None = Field(default=None, max_length=255)
    correlation_id: str | None = None
    # The research service's own id for the organisation, so Outreach can ask it for details.
    company_id: int | None = None
    # Sending the same approved lead twice carries the same key, so a receiver can ignore the second.
    idempotency_key: str | None = None

    @field_validator("verified")
    @classmethod
    def _only_verified(cls, value: bool) -> bool:
        if not value:
            raise ValueError("only a verified lead may be sent to Outreach")
        return value

    @field_validator("source_type")
    @classmethod
    def _only_primary(cls, value: str) -> str:
        if value != "primary":
            raise ValueError("only a lead confirmed on a primary source may be sent to Outreach")
        return value

    @model_validator(mode="after")
    def _vouched_for(self) -> "LeadPayload":
        if self.approval_status == "approved" and not (self.approved_by and self.approved_at):
            raise ValueError("an approved lead needs approved_by and approved_at")
        if self.approval_status == "pending_approval" and not (self.submitted_by and self.submitted_at):
            raise ValueError("a submission needs submitted_by and submitted_at")
        return self

    @model_validator(mode="after")
    def _contact_needed(self) -> "LeadPayload":
        if not (self.email or self.phone):
            raise ValueError("a lead needs an email or a phone read from the organisation's website")
        return self
