"""The chat panel's read-only view of the leads: "show the declined leads".

The list is built here and shown to the owner. It is not sent back to the model.
"""
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m

SHOWN = 25
LABELS = {"call_requested": "call requested", "declined": "declined", "handed_off": "with a person",
          "opted_out": "opted out", "new": "new"}
GROUPS = {
    "call_requested": ("call_requested",),
    "declined": ("declined",),
    "handed_off": ("handed_off",),
    "opted_out": ("opted_out",),
    "waiting": ("trucks", "tracking", "timing", "call"),
    "new": ("new",),
}


class LeadFilter(BaseModel):
    status: Literal["all", "call_requested", "declined", "handed_off", "opted_out", "waiting", "new"] = Field(
        default="all", description="waiting means partway through the questions.")
    language: Literal["any", "en", "ta"] = "any"
    search: str = Field(default="", max_length=100, description="Part of a lead's name or phone number.")


def _matches(row: m.Conversation, search: str) -> bool:
    text = search.strip().casefold()
    digits = "".join(c for c in text if c.isdigit())
    return not text or text in (row.name or "").casefold() or (len(digits) >= 4 and digits in row.phone)


def list_leads(session: Session, wanted: LeadFilter) -> str:
    query = select(m.Conversation).order_by(m.Conversation.updated_at.desc(), m.Conversation.id.desc())
    if wanted.status != "all":
        query = query.where(m.Conversation.state.in_(GROUPS[wanted.status]))
    if wanted.language != "any":
        query = query.where(m.Conversation.language == wanted.language)
    rows: list[Any] = [r for r in session.scalars(query) if _matches(r, wanted.search)]
    what = "leads" if wanted.status == "all" else f"{wanted.status.replace('_', ' ')} leads"
    if wanted.search.strip():
        what += f" matching '{wanted.search.strip()}'"
    if not rows:
        return f"No {what} found."
    shown = "; ".join(f"{i}. {r.name or 'No name'} ({r.phone}, {LABELS.get(r.state, 'waiting')})" for i, r in enumerate(rows[:SHOWN], 1))
    more = f"; and {len(rows) - SHOWN} more" if len(rows) > SHOWN else ""
    return f"{len(rows)} {what}: {shown}{more}."
