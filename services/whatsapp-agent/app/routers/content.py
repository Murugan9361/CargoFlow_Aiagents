"""What the agent is allowed to say: approved FAQs and the approved first message."""
from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit.guards import contains_price

from app import models as m
from app.services.flow import TEXT

router = APIRouter(tags=["content"])


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine()) as session:
        yield session


def _no_price(*texts: str) -> None:
    if any(contains_price(t) for t in texts):
        raise HTTPException(422, "Prices are not allowed: a person quotes them.")


class FaqIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=500)
    answer: str = Field(min_length=2, max_length=1500)
    approved: bool = False


class FaqOut(FaqIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class Faqs(BaseModel):
    faqs: list[FaqOut]
    # Questions the AI could not answer and no FAQ covers yet.
    unanswered: list[str]


@router.get("/faqs", response_model=Faqs)
def list_faqs(session: Session = Depends(get_session)) -> Faqs:
    rows = session.scalars(select(m.Faq).order_by(m.Faq.id)).all()
    known = {r.question.casefold() for r in rows}
    asked: dict[str, None] = {}
    for lead in session.scalars(select(m.Conversation.lead).order_by(m.Conversation.updated_at.desc()).limit(500)):
        for question in (lead or {}).get("open_questions", []):
            if question.casefold() not in known:
                asked[question] = None
    return Faqs(faqs=[FaqOut.model_validate(r) for r in rows], unanswered=list(asked)[:10])


@router.post("/faqs", response_model=FaqOut, status_code=201)
def add_faq(body: FaqIn, session: Session = Depends(get_session)) -> FaqOut:
    _no_price(body.answer)
    row = m.Faq(**body.model_dump())
    session.add(row)
    session.commit()
    return FaqOut.model_validate(row)


@router.put("/faqs/{faq_id}", response_model=FaqOut)
def change_faq(faq_id: int, body: FaqIn, session: Session = Depends(get_session)) -> FaqOut:
    _no_price(body.answer)
    row = session.get(m.Faq, faq_id)
    if row is None:
        raise HTTPException(404, "FAQ not found")
    row.question, row.answer, row.approved = body.question, body.answer, body.approved
    session.commit()
    return FaqOut.model_validate(row)


@router.delete("/faqs/{faq_id}")
def remove_faq(faq_id: int, session: Session = Depends(get_session)) -> dict[str, int]:
    row = session.get(m.Faq, faq_id)
    if row is not None:
        session.delete(row)
        session.commit()
    return {"deleted": faq_id}


class FirstMessageOut(BaseModel):
    language: str
    text: str
    custom: bool


class FirstMessageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(max_length=1000, description="Empty goes back to the built-in greeting.")


def _current(session: Session, language: str) -> FirstMessageOut:
    row = session.get(m.FirstMessage, language)
    return FirstMessageOut(language=language, text=row.text if row else TEXT[language]["greet"], custom=row is not None)


@router.get("/first-message", response_model=list[FirstMessageOut])
def first_messages(session: Session = Depends(get_session)) -> list[FirstMessageOut]:
    return [_current(session, language) for language in ("en", "ta")]


@router.put("/first-message/{language}", response_model=FirstMessageOut)
def approve_first_message(
    language: Literal["en", "ta"], body: FirstMessageIn, session: Session = Depends(get_session)
) -> FirstMessageOut:
    row = session.get(m.FirstMessage, language)
    if not body.text:
        if row is not None:
            session.delete(row)
    else:
        if "STOP" not in body.text:
            raise HTTPException(422, "The message must tell the lead they can reply STOP.")
        _no_price(body.text)
        session.merge(m.FirstMessage(language=language, text=body.text))
    session.commit()
    return _current(session, language)
