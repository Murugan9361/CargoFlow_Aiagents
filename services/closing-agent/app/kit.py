"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, draft_action

from app.config import SERVICE_NAME
from app.db import Base

class ProposalDraft(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    company: str = Field(description="Company the proposal is for.")
    sections: list[str] = Field(min_length=1, max_length=10, description="Proposal sections in plain text. No prices: the salesperson adds them.")


spec = AgentSpec(
    agent_id="closing",
    service=SERVICE_NAME,
    name="Closing Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[draft_action(lambda: kit, name="save_proposal_draft", kind="proposal", description="Save a proposal outline as a draft for approval. It never contains prices.", params=ProposalDraft, title=lambda a: f"Proposal: {a['company']}", noun="Proposal")],
    tools=["google_docs"],
    manual_kinds=("proposal", "template", "objection", "followup"),
)
kit = AgentKit(spec, Base)
