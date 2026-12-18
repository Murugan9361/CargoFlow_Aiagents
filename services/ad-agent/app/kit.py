"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import Action, ActionError, AgentKit, AgentSpec

from app.config import SERVICE_NAME
from app.db import Base



class CreateAd(BaseModel):
    category_id: str = Field(description="One of the category ids listed in the action description.")
    product: str | None = Field(default=None, description="A product inside that category, or empty for the whole category.")


def _catalog_text() -> str:
    from app.catalog import load_catalog

    return "; ".join(f"{c.id} (products: {', '.join(c.products)})" for c in load_catalog().values())


async def create_ad(args: dict) -> dict:
    """The same draft the 'Generate ad' button makes. It is saved as a draft: nothing is published."""
    from app.main import get_engine
    from app.routers import create_draft
    from app.schemas import DraftCreate

    try:
        with Session(get_engine()) as session:
            draft = await create_draft(DraftCreate(category_id=args["category_id"], product=args.get("product")), session, "default")
            draft_id = draft.id
    except HTTPException as exc:
        raise ActionError(str(exc.detail)) from None
    return {"draft_id": draft_id, "message": f"Ad draft #{draft_id} saved. It is waiting on the page for approval; nothing is published."}


spec = AgentSpec(
    agent_id="ad",
    service=SERVICE_NAME,
    name="Ad Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name="create_ad",
            description="Write an English, Tamil and Hindi ad draft for a category. Categories: " + _catalog_text(),
            handler=create_ad,
            params=CreateAd,
            refreshes=["ads"],
        )
    ],
    tools=["canva_design", "meta_ads", "google_ads"],
)
kit = AgentKit(spec, Base)
