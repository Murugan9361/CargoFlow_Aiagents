"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, score_lead_action

from app.config import SERVICE_NAME
from app.db import Base

class ScoreLead(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    business_type: int = Field(ge=0, le=20)
    contact_role: int = Field(ge=0, le=20)
    size: int = Field(ge=0, le=15)
    pain: int = Field(ge=0, le=15)
    timeline: int = Field(ge=0, le=15)
    budget_fit: int = Field(ge=0, le=15, description="0 if budget was not discussed.")
    notes: str = Field(default="", description="One line on why.")


spec = AgentSpec(
    agent_id="qualifier",
    service=SERVICE_NAME,
    name="Qualifier Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[score_lead_action(lambda: kit, ScoreLead)],
    tools=["crm", "scorecard"],
)
kit = AgentKit(spec, Base)
