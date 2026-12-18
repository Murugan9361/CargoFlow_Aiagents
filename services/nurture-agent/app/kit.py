"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, draft_action

from app.config import SERVICE_NAME
from app.db import Base

class NurtureMessage(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    day: int = Field(default=3, ge=1, le=90, description="Days after the last contact.")
    message: str = Field(max_length=1000, description="The follow-up message, no prices.")


spec = AgentSpec(
    agent_id="nurture",
    service=SERVICE_NAME,
    name="Nurture Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[draft_action(lambda: kit, name="save_nurture_message", kind="nurture_message", description="Save a follow-up message as a draft for approval. Nothing is sent.", params=NurtureMessage, title=lambda a: f"Follow-up day {a['day']}", noun="Follow-up")],
    tools=["whatsapp", "apollo_email"],
)
kit = AgentKit(spec, Base)
