"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from cargoflow_shared.agent_kit import AgentKit, AgentSpec

from app.config import SERVICE_NAME
from app.db import Base

spec = AgentSpec(
    agent_id="calling",
    service=SERVICE_NAME,
    name="Calling Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    tools=["sarvam_voice", "calendar"],
)
kit = AgentKit(spec, Base)
