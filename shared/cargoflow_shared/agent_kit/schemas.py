"""What an agent says back: structured, validated, shown as cards (raw JSON stays available)."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ResultCard(BaseModel):
    kind: Literal["text", "list", "table", "score", "draft", "handoff"] = "text"
    title: str
    body: str | None = None
    items: list[dict[str, str]] = Field(default_factory=list)


class ActionCall(BaseModel):
    """Ask the service to do real work (start a run, make a draft). Names come from AgentSpec.actions."""

    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class AgentReply(BaseModel):
    """The default reply. Agents with richer results subclass this and set AgentSpec.reply_schema."""

    summary: str
    cards: list[ResultCard] = Field(default_factory=list)
    answerable: bool = True
    handover_required: bool = False
    handover_reason: str | None = None
    # An agent id from this agent's allowed connections, or null. Anything else is dropped.
    suggested_next: str | None = None
    trigger: str | None = None
    lead_id: str | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    payload: dict[str, Any] = Field(default_factory=dict)
    # Set only when the user asked for the work. The result is added to the cards by the service.
    action: ActionCall | None = None
