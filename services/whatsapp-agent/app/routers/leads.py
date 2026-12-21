"""The two endpoints the Ad and Outreach agents call, and the dashboard's view of what they sent."""
import hmac
import logging
import os
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import conversations, intake

log = logging.getLogger(__name__)
router = APIRouter(tags=["leads"])


def _engine(request: Request) -> Engine:
    return request.app.state.engine()


def agent_key(variable: str) -> Any:
    """Each sending agent has its own key, so one cannot post as the other."""

    def check(x_agent_key: str = Header("")) -> None:
        expected = os.environ.get(variable, "").strip()
        if not expected:
            raise HTTPException(503, f"This endpoint is off until {variable} is set")
        if not hmac.compare_digest(x_agent_key.encode(), expected.encode()):
            log.warning("lead rejected: wrong or missing key for %s", variable)
            raise HTTPException(401, "Invalid agent key")

    return check


class AgentLead(intake.LeadIn):
    """The fields both senders must give."""

    lead_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255, validation_alias=AliasChoices("name", "customer_name", "prospect_name"))
    phone: str = Field(min_length=8, max_length=32, validation_alias=AliasChoices("phone", "phone_number"))
    campaign: str = Field(min_length=1, max_length=255, validation_alias=AliasChoices("campaign_name", "campaign"))
    context: str = Field(min_length=1, max_length=4000,
                         validation_alias=AliasChoices("context", "customer_context", "prospect_context"))
    opted_in: bool = Field(validation_alias=AliasChoices("consent", "opted_in", "consent_status"))


class AdLead(AgentLead):
    source: Literal["ad_agent"]
    campaign_id: str = Field(min_length=1, max_length=64)


class OutreachLead(AgentLead):
    source: Literal["outreach_agent"]


async def _accept(body: AgentLead, request: Request, response: Response, engine: Engine) -> intake.LeadResult:
    provider = request.app.state.provider
    result = intake.receive_lead(engine, body, provider.name)
    if result is None:
        raise HTTPException(422, "Not a valid phone number")
    await conversations.send_pending(engine, provider)
    response.status_code = 200 if result.duplicate else 201
    return result


@router.post("/api/v1/leads/from-ad-agent", response_model=intake.LeadResult,
             dependencies=[Depends(agent_key("AD_AGENT_API_KEY"))])
async def from_ad_agent(body: AdLead, request: Request, response: Response,
                        engine: Engine = Depends(_engine)) -> intake.LeadResult:
    return await _accept(body, request, response, engine)


@router.post("/api/v1/leads/from-outreach-agent", response_model=intake.LeadResult,
             dependencies=[Depends(agent_key("OUTREACH_AGENT_API_KEY"))])
async def from_outreach_agent(body: OutreachLead, request: Request, response: Response,
                              engine: Engine = Depends(_engine)) -> intake.LeadResult:
    return await _accept(body, request, response, engine)


class LeadRow(BaseModel):
    id: int
    lead_id: str | None
    name: str | None
    phone: str
    email: str | None
    campaign_name: str | None
    campaign_id: str | None
    original_source: str
    sources: list[str]
    context: str | None
    product_interest: str | None
    requirements: str | None
    budget: str | None
    timeline: str | None
    location: str | None
    language: str | None
    consent: bool | None
    created_at: datetime
    updated_at: datetime


class Received(BaseModel):
    source: str
    campaign_name: str | None
    duplicate: bool
    intro_queued: bool
    received_at: datetime
    payload: dict[str, Any]


class LeadDetail(LeadRow):
    details: dict[str, Any]
    extra: dict[str, Any]
    conversation_id: int | None
    history: list[Received]


def _fields(record: m.Lead) -> dict[str, Any]:
    return {k: getattr(record, k) for k in LeadRow.model_fields}


@router.get("/lead-inputs", response_model=list[LeadRow])
def list_lead_inputs(limit: int = Query(500, ge=1, le=1000), engine: Engine = Depends(_engine)) -> list[LeadRow]:
    with Session(engine) as session:
        rows = session.scalars(select(m.Lead).order_by(m.Lead.created_at.desc(), m.Lead.id.desc()).limit(limit))
        return [LeadRow(**_fields(r)) for r in rows]


@router.get("/lead-inputs/{record_id}", response_model=LeadDetail)
def get_lead_input(record_id: int, engine: Engine = Depends(_engine)) -> LeadDetail:
    with Session(engine) as session:
        record = session.get(m.Lead, record_id)
        if record is None:
            raise HTTPException(404, "Lead not found")
        history = session.scalars(
            select(m.LeadInput).where(m.LeadInput.lead_record_id == record_id).order_by(m.LeadInput.id))
        return LeadDetail(
            **_fields(record), details=record.details, extra=record.extra,
            conversation_id=session.scalar(select(m.Conversation.id).where(m.Conversation.phone == record.phone)),
            history=[Received.model_validate(x, from_attributes=True) for x in history],
        )
