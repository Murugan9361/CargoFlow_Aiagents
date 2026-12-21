"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, score_lead_action

from app.config import SERVICE_NAME
from app.db import Base

class ScoreLead(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    factors: dict[str, int] = Field(
        description="Points per scorecard factor key from the Business profile. Leave out a factor that was not shown."
    )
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
