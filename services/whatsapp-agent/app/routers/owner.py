"""Buttons on the WhatsApp Agent page."""
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.services import conversations, owner

router = APIRouter(tags=["owner"])


def _refused(exc: Exception) -> HTTPException:
    if isinstance(exc, owner.NotFound):
        return HTTPException(404, "Conversation not found")
    return HTTPException(409, str(exc))


class PassBody(BaseModel):
    to: Literal["calling", "handoff"]
    confirmed: bool = False  # the owner says the lead agreed to a call


@router.post("/conversations/{conversation_id}/pass")
def pass_lead(conversation_id: int, body: PassBody, request: Request) -> dict[str, str]:
    try:
        owner.pass_by_hand(request.app.state.engine(), conversation_id, body.to, body.confirmed)
    except (owner.NotFound, owner.NotAllowed) as exc:
        raise _refused(exc) from None
    return {"passed_to": body.to}


@router.post("/briefing", response_model=owner.Briefing)
async def briefing(request: Request) -> Any:
    return await owner.briefing(request.app.state.engine())


@router.get("/winback", response_model=list[owner.QuietLead])
def quiet(request: Request) -> Any:
    with Session(request.app.state.engine()) as session:
        return owner.quiet_leads(session, request.app.state.provider.name)


@router.post("/winback/{conversation_id}/draft", response_model=owner.Draft)
async def draft(conversation_id: int, request: Request) -> Any:
    try:
        return await owner.draft_winback(request.app.state.engine(), conversation_id)
    except (owner.NotFound, owner.NotAllowed) as exc:
        raise _refused(exc) from None


class SendBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=1000)


@router.post("/winback/{conversation_id}/send")
async def send(conversation_id: int, body: SendBody, request: Request) -> dict[str, int]:
    engine, provider = request.app.state.engine(), request.app.state.provider
    try:
        owner.send_winback(engine, conversation_id, body.text, provider.name)
    except (owner.NotFound, owner.NotAllowed) as exc:
        raise _refused(exc) from None
    await conversations.send_pending(engine, provider)
    return {"sent_to": conversation_id}


@router.post("/conversations/{conversation_id}/message-draft", response_model=owner.Draft)
async def message_draft(conversation_id: int, request: Request) -> Any:
    try:
        return await owner.draft_message(request.app.state.engine(), conversation_id)
    except (owner.NotFound, owner.NotAllowed) as exc:
        raise _refused(exc) from None
