"""The lead the Research Agent sends to the Outreach Agent. Defined once, used by both services."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LeadSource(BaseModel):
    url: str
    fetched_at: datetime | None = None


class LeadEmail(BaseModel):
    value: str
    kind: str = "role"  # "role" (info@, admissions@) or "personal"
    evidence: dict | None = None  # source_url, fetched_at, snippet, method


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
    verified: bool
    run_id: int
    approved_by: str
    approved_at: datetime
    correlation_id: str | None = None
    # The research service's own id for the organisation, so Outreach can ask it for details.
    company_id: int | None = None

    @field_validator("verified")
    @classmethod
    def _only_verified(cls, value: bool) -> bool:
        if not value:
            raise ValueError("only a verified lead may be sent to Outreach")
        return value

    @model_validator(mode="after")
    def _contact_needed(self) -> "LeadPayload":
        if not (self.email or self.phone):
            raise ValueError("a lead needs an email or a phone read from the organisation's website")
        return self
