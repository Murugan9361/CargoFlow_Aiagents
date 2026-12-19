"""Leads arriving from the Ad and Outreach agents: one record per phone number, then the introduction."""
import json
import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit.guards import strip_prices

from app import models as m
from app.services import conversations
from app.services.flow import State, introduction

log = logging.getLogger(__name__)

MAX_PAYLOAD = 32_000  # characters of JSON
LANGUAGES = {"en": "en", "english": "en", "ta": "ta", "tamil": "ta"}
AD_FIELDS = ("ad_platform", "ad_id", "ad_name", "customer_message", "lead_created_at", "campaign_details")
OUTREACH_FIELDS = ("company", "designation", "industry", "website", "linkedin_url", "outreach_campaign_id",
                   "outreach_channel", "interaction_history", "last_contacted_at", "prospect_details")
# Record column <- incoming field
COPIED = {"lead_id": "lead_id", "name": "name", "email": "email", "campaign_name": "campaign",
          "campaign_id": "campaign_id", "context": "context", "product_interest": "product_interest",
          "requirements": "requirements", "budget": "budget", "timeline": "timeline", "location": "location"}


class LeadIn(BaseModel):
    """What any sender may give. Unknown fields are kept."""

    model_config = ConfigDict(extra="allow", str_strip_whitespace=True, coerce_numbers_to_str=True)

    phone: str = Field(max_length=32)
    name: str | None = Field(None, max_length=255)
    email: str | None = Field(None, max_length=255)
    source: str = Field("unknown", max_length=64)
    campaign: str | None = Field(None, max_length=255)
    campaign_id: str | None = Field(None, max_length=64)
    context: str | None = Field(None, max_length=4000)
    lead_id: str | None = Field(None, max_length=64)
    product_interest: str | None = Field(None, max_length=255)
    requirements: str | None = Field(None, max_length=4000)
    budget: str | None = Field(None, max_length=128)
    timeline: str | None = Field(None, max_length=128)
    location: str | None = Field(None, max_length=255)
    language: str | None = Field(None, max_length=32)
    company: str | None = Field(None, max_length=255)
    opted_in: bool | None = None  # WhatsApp consent. Without a yes, nothing is sent.

    @model_validator(mode="after")
    def _not_too_big(self) -> "LeadIn":
        if len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False)) > MAX_PAYLOAD:
            raise ValueError("the lead data is too large")
        return self


class LeadResult(BaseModel):
    conversation_id: int
    lead_record_id: int
    duplicate: bool
    intro_queued: bool


def _merge(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Fills gaps. What is already known stays."""
    return {**{k: v for k, v in new.items() if v not in (None, "", [], {})}, **old}


def _record(session: Session, lead: LeadIn, phone: str) -> tuple[m.Lead, bool]:
    record = session.scalar(select(m.Lead).where(m.Lead.phone == phone).with_for_update())
    duplicate = record is not None
    if record is None:
        record = m.Lead(phone=phone, original_source=lead.source, sources=[], details={}, extra={})
        session.add(record)
    for column, field in COPIED.items():
        if not getattr(record, column) and (value := getattr(lead, field)):
            setattr(record, column, value)
    record.language = record.language or LANGUAGES.get((lead.language or "").lower())
    # A "no" from anyone stands; a "yes" only fills in where nobody has answered.
    if lead.opted_in is False:
        record.consent = False
    elif record.consent is None:
        record.consent = lead.opted_in
    record.sources = sorted({*record.sources, lead.source})

    known = set(LeadIn.model_fields)
    unknown = dict(lead.model_extra or {})
    given = {**unknown, "company": lead.company}
    details = dict(record.details)
    for group, fields in (("ad", AD_FIELDS), ("outreach", OUTREACH_FIELDS)):
        mine = {k: given[k] for k in fields if given.get(k) not in (None, "")}
        if mine:
            details[group] = _merge(details.get(group, {}), mine)
    record.details = details
    listed = {*AD_FIELDS, *OUTREACH_FIELDS, *known}
    record.extra = _merge(record.extra, {k: v for k, v in unknown.items() if k not in listed})
    session.flush()
    return record, duplicate


def _store(engine: Engine, lead: LeadIn, phone: str, provider: str) -> LeadResult:
    with Session(engine) as session, session.begin():
        record, duplicate = _record(session, lead, phone)
        conv = session.scalar(select(m.Conversation).where(m.Conversation.phone == phone).with_for_update())
        duplicate = duplicate or conv is not None
        if conv is None:
            conv = m.Conversation(phone=phone, provider=provider, name=record.name, language=record.language or "en",
                                  state=State.NEW, answers={}, lead={})
            session.add(conv)
            session.flush()
        conv.name = conv.name or record.name
        conv.lead = {
            **(conv.lead or {}),
            **{k: v for k, v in {"email": record.email, "company": record.details.get("outreach", {}).get("company"),
                                 "campaign": record.campaign_name, "context": record.context,
                                 "lead_id": record.lead_id}.items() if v},
            "sources": record.sources,
            "opted_in": record.consent is True,
        }
        if record.consent is False:
            conv.lead = {**conv.lead, "followup_consent": False}
            conv.followups_sent = 99
        # What the lead already told the sender is not asked again.
        conv.answers = _merge(conv.answers, {
            "requirement": record.requirements, "product_interest": record.product_interest,
            "budget": record.budget, "timeline": record.timeline,
        })

        # Only an untouched chat gets the introduction. Meta allows a business to open a chat with an
        # approved template only, which this agent cannot send yet, so nothing goes out on the real provider.
        spoken = session.scalar(select(m.Message.id).where(m.Message.conversation_id == conv.id).limit(1))
        intro = (conv.state == State.NEW and not spoken and record.consent is True and provider == "mock"
                 and conversations.is_enabled(session))
        if intro:
            topic = record.product_interest or record.campaign_name
            approved = session.get(m.FirstMessage, conv.language)
            turn = introduction(conv.language, conv.name, strip_prices(topic) if topic else None, conv.answers,
                                approved.text if approved else None)
            conv.state = turn.state
            for reply in turn.replies:
                session.add(m.Message(conversation_id=conv.id, direction="out", sender="agent",
                                      text=reply, status="pending"))
        session.add(m.LeadInput(
            lead_record_id=record.id, source=lead.source, campaign_name=lead.campaign,
            payload=lead.model_dump(mode="json", exclude_unset=True), duplicate=duplicate, intro_queued=intro,
        ))
        return LeadResult(conversation_id=conv.id, lead_record_id=record.id, duplicate=duplicate, intro_queued=intro)


def receive_lead(engine: Engine, lead: LeadIn, provider: str) -> LeadResult | None:
    phone = conversations.normalize_phone(lead.phone)
    if not phone:
        return None
    try:
        result = _store(engine, lead, phone, provider)
    except IntegrityError:  # the same new number arrived twice at once
        result = _store(engine, lead, phone, provider)
    log.info("lead received", extra={"source": lead.source, "lead_record_id": result.lead_record_id,
                                     "duplicate": result.duplicate, "intro_queued": result.intro_queued})
    return result
