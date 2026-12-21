"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, call_permission_action, draft_action

from app.config import SERVICE_NAME
from app.db import Base

class CallPermission(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    consent: bool | None = Field(default=None, description="True only if consent is on record. Leave unset if unknown.")
    asked_for_call: bool | None = Field(default=None, description="True only if the lead asked for a call or callback.")
    dnd: bool | None = Field(default=None, description="True if the lead is on the Do Not Disturb list.")


class CallScript(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    opening: str = Field(description="Opening line.")
    questions: list[str] = Field(max_length=8, description="Questions to ask.")
    closing: str = Field(description="How to close the call, no prices.")


spec = AgentSpec(
    agent_id="calling",
    service=SERVICE_NAME,
    name="Calling Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        call_permission_action(lambda: kit, CallPermission),
        draft_action(lambda: kit, name="save_call_script", kind="call_script", description="Save a call script as a draft for approval. No call is made.", params=CallScript, title=lambda a: "Call script", noun="Call script"),
    ],
    tools=["sarvam_voice", "calendar"],
)
kit = AgentKit(spec, Base)
