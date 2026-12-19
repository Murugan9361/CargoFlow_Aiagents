"""HTTP API. Authentication is the gateway's job, as with the other agents."""
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import models as m
from app import progress as lead_progress
from app.services import brain, conversations, followups, human, intake, stats as stats_service

router = APIRouter(tags=["whatsapp"])
DEMO_PAGE = Path(__file__).resolve().parents[1] / "static" / "demo.html"


def get_engine(request: Request) -> Engine:
    return request.app.state.engine()


def get_session(engine: Engine = Depends(get_engine)) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


class Incoming(BaseModel):
    phone: str
    text: str = Field(min_length=1, max_length=4096)
    name: str | None = Field(None, max_length=255)
    message_id: str | None = Field(None, min_length=1, max_length=191)


class MessageOut(BaseModel):
    id: int
    direction: str
    sender: str
    text: str
    status: str
    created_at: datetime


class ConversationOut(BaseModel):
    id: int
    phone: str
    name: str | None
    language: str
    state: str
    answers: dict[str, Any]
    updated_at: datetime
    lead: dict[str, Any] | None = None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


def detail(session: Session, conversation_id: int) -> ConversationDetail:
    conv = session.get(m.Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    messages = session.scalars(
        select(m.Message).where(m.Message.conversation_id == conversation_id).order_by(m.Message.id)
    )
    return ConversationDetail.model_validate(
        {**_fields(conv), "messages": [MessageOut.model_validate(x, from_attributes=True) for x in messages]}
    )


def _fields(conv: m.Conversation) -> dict[str, Any]:
    return {k: getattr(conv, k) for k in ConversationOut.model_fields}


@router.post("/webhook/mock", response_model=ConversationDetail)
async def mock_webhook(body: Incoming, request: Request, engine: Engine = Depends(get_engine)) -> ConversationDetail:
    """Simulates a WhatsApp message arriving from a lead. Disabled unless the provider is the mock."""
    provider = request.app.state.provider
    if not provider.is_mock:
        raise HTTPException(404, "Not found")
    phone = conversations.normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Not a valid phone number")
    conversation_id = conversations.receive(engine, phone, body.name, body.text, body.message_id)
    await brain.answer_pending(engine)
    await conversations.send_pending(engine, provider)
    with Session(engine) as session:
        return detail(session, conversation_id)


@router.post("/leads", response_model=intake.LeadResult)
async def add_lead(
    body: intake.LeadIn, request: Request, engine: Engine = Depends(get_engine)
) -> intake.LeadResult:
    """A lead from the Ad or Outreach agent. A number already known is updated, never duplicated."""
    provider = request.app.state.provider
    result = intake.receive_lead(engine, body, provider.name)
    if result is None:
        raise HTTPException(422, "Not a valid phone number")
    await conversations.send_pending(engine, provider)
    return result


@router.get("/progress", response_model=list[lead_progress.Progress])
def list_progress(
    limit: int = Query(500, ge=1, le=1000), session: Session = Depends(get_session)
) -> list[lead_progress.Progress]:
    return lead_progress.progress(session, limit)


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    state: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> list[ConversationOut]:
    stmt = select(m.Conversation).order_by(m.Conversation.updated_at.desc()).limit(limit)
    if state:
        stmt = stmt.where(m.Conversation.state == state)
    return [ConversationOut(**_fields(c)) for c in session.scalars(stmt)]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: int, session: Session = Depends(get_session)) -> ConversationDetail:
    return detail(session, conversation_id)


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


@router.post("/conversations/{conversation_id}/reply", response_model=ConversationDetail)
async def human_reply(
    conversation_id: int, body: Reply, request: Request, engine: Engine = Depends(get_engine)
) -> ConversationDetail:
    """A salesperson answers the lead. This takes over the chat: the agent stops replying."""
    if not body.text.strip():
        raise HTTPException(422, "The reply is empty")
    try:
        human.reply(engine, conversation_id, body.text.strip(), provider=request.app.state.provider.name)
    except human.NotFound:
        raise HTTPException(404, "Conversation not found") from None
    except human.NotAllowed as exc:
        raise HTTPException(409, str(exc)) from None
    await conversations.send_pending(engine, request.app.state.provider)
    with Session(engine) as session:
        return detail(session, conversation_id)


@router.post("/webhook/mock/conversations/{conversation_id}/follow-up", response_model=ConversationDetail)
async def mock_follow_up(
    conversation_id: int, request: Request, engine: Engine = Depends(get_engine)
) -> ConversationDetail:
    """Sends the next follow-up now instead of waiting hours. For the demo page; mock provider only."""
    provider = request.app.state.provider
    if not provider.is_mock:
        raise HTTPException(404, "Not found")
    if not followups.queue_now(engine, conversation_id):
        raise HTTPException(409, "No follow-up is possible: the agent is off, the chat is not waiting "
                                 "for the lead, or both follow-ups were already sent.")
    await conversations.send_pending(engine, provider)
    with Session(engine) as session:
        return detail(session, conversation_id)


class SettingsBody(BaseModel):
    enabled: bool


@router.get("/settings", response_model=SettingsBody)
def read_settings(session: Session = Depends(get_session)) -> SettingsBody:
    return SettingsBody(enabled=conversations.is_enabled(session))


@router.put("/settings", response_model=SettingsBody)
def write_settings(body: SettingsBody, engine: Engine = Depends(get_engine)) -> SettingsBody:
    conversations.set_enabled(engine, body.enabled)
    return body


@router.get("/stats", response_model=stats_service.Stats)
def stats(session: Session = Depends(get_session)) -> stats_service.Stats:
    return stats_service.compute(session)


@router.get("/demo", include_in_schema=False)
def demo() -> FileResponse:
    return FileResponse(DEMO_PAGE, media_type="text/html")
