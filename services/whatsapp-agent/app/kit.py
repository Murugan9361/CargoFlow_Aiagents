"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, draft_action

from app.config import SERVICE_NAME
from app.db import Base

class MessageDraft(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    language: str = Field(default="en", description="en, ta or hi.")
    message: str = Field(max_length=1000, description="The WhatsApp message, no prices.")


spec = AgentSpec(
    agent_id="whatsapp",
    service=SERVICE_NAME,
    name="WhatsApp Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[draft_action(lambda: kit, name="save_message_draft", kind="whatsapp_message", description="Save a WhatsApp message as a draft for approval. Nothing is sent.", params=MessageDraft, title=lambda a: f"WhatsApp ({a['language']})", noun="Message")],
    tools=["interakt_or_gallabox"],
)
kit = AgentKit(spec, Base)
