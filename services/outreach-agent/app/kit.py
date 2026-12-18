"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, draft_action

from app.config import SERVICE_NAME
from app.db import Base

class EmailSequence(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    company: str = Field(description="Company the sequence is for.")
    emails: list[str] = Field(min_length=1, max_length=5, description="Email bodies in order, no prices.")
    subject: str = Field(description="Subject line for the first email.")


spec = AgentSpec(
    agent_id="outreach",
    service=SERVICE_NAME,
    name="Outreach Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[draft_action(lambda: kit, name="save_email_sequence", kind="email_sequence", description="Save a short email sequence as a draft for approval. Nothing is sent.", params=EmailSequence, title=lambda a: f"Emails: {a['company']}", noun="Email sequence")],
    tools=["apollo_sequences", "gmail"],
)
kit = AgentKit(spec, Base)
