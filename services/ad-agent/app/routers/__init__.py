"""HTTP API. The gateway serves these as /api/ad/* and does the authentication."""
import logging
from collections.abc import Iterator
from typing import Literal

from anthropic import AnthropicError
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.llm import LLMError

from app import models as m
from app.catalog import Category, load_catalog
from app.schemas import DraftCreate, DraftOut
from app.services.copywriter import write_copy

router = APIRouter(tags=["ads"])


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.get_engine()) as session:
        yield session


@router.get("/categories", response_model=list[Category])
def categories() -> list[Category]:
    return list(load_catalog().values())


@router.post("/drafts", response_model=DraftOut, status_code=201)
async def create_draft(
    body: DraftCreate, session: Session = Depends(get_session), x_company_id: str = Header("default")
) -> m.AdDraft:
    category = load_catalog().get(body.category_id)
    if category is None:
        raise HTTPException(404, "Unknown category")
    if body.product is not None and body.product not in category.products:
        raise HTTPException(422, "Product is not in this category")
    try:
        copy, source = await write_copy(category, body.product)
    except (LLMError, AnthropicError):
        logging.getLogger(__name__).exception("ad copy generation failed")
        raise HTTPException(502, "Could not generate the ad copy") from None

    def save() -> m.AdDraft:
        draft = m.AdDraft(
            company_id=x_company_id, category_id=category.id, product=body.product, copy_source=source, content=copy.model_dump()
        )
        session.add(draft)
        session.commit()
        session.refresh(draft)
        return draft

    return await run_in_threadpool(save)


@router.get("/drafts", response_model=list[DraftOut])
def list_drafts(session: Session = Depends(get_session), x_company_id: str = Header("default")) -> list[m.AdDraft]:
    return list(session.scalars(select(m.AdDraft).where(m.AdDraft.company_id == x_company_id).order_by(m.AdDraft.id.desc())))


def _decide(session: Session, draft_id: int, status: Literal["approved", "rejected"], company: str) -> m.AdDraft:
    found = session.get(m.AdDraft, draft_id)
    if found is None or found.company_id != company:
        raise HTTPException(404, "Unknown draft")
    # Conditional update, so two people deciding at once cannot both succeed.
    result = session.execute(
        update(m.AdDraft).where(m.AdDraft.id == draft_id, m.AdDraft.status == "draft").values(status=status)
    )
    session.commit()
    draft = session.get(m.AdDraft, draft_id)
    if draft is None:
        raise HTTPException(404, "Unknown draft")
    if result.rowcount == 0:
        raise HTTPException(409, f"This draft is already {draft.status}")
    return draft


@router.post("/drafts/{draft_id}/approve", response_model=DraftOut)
def approve(draft_id: int, session: Session = Depends(get_session), x_company_id: str = Header("default")) -> m.AdDraft:
    return _decide(session, draft_id, "approved", x_company_id)


@router.post("/drafts/{draft_id}/reject", response_model=DraftOut)
def reject(draft_id: int, session: Session = Depends(get_session), x_company_id: str = Header("default")) -> m.AdDraft:
    return _decide(session, draft_id, "rejected", x_company_id)
