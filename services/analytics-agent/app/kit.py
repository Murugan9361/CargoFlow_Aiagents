"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, funnel_report_action

from app.config import SERVICE_NAME
from app.db import Base

class FunnelReport(BaseModel):
    pass


spec = AgentSpec(
    agent_id="analytics",
    service=SERVICE_NAME,
    name="Analytics Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[funnel_report_action(lambda: kit, FunnelReport)],
    tools=["crm_read", "slack"],
    manual_kinds=("report", "fix"),
)
kit = AgentKit(spec, Base)
