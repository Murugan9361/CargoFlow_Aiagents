"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, draft_action
from cargoflow_shared.agent_kit.kit import Action
from cargoflow_shared.agent_kit.schemas import AgentReply

from app.config import SERVICE_NAME, Settings
from app.db import Base
from app.lead_list import LeadFilter

class OwnerReply(AgentReply):
    """The chat's answer, plus what the owner is likely to ask next (shown as buttons)."""

    follow_ups: list[str] = Field(default_factory=list, description="Three short next questions from the owner.")


class MessageDraft(BaseModel):
    lead_id: str | None = Field(default=None, description="Lead id if the user gave one.")
    language: str = Field(default="en", description="en, ta or hi.")
    message: str = Field(max_length=1000, description="The WhatsApp message, no prices.")


async def _lead_received(passed: dict, correlation_id: str | None) -> None:
    """A lead handed over by the Ad or Outreach agent gets a chat and, with consent, the introduction."""
    from app.services import intake  # imported late: intake needs this module

    details = passed.get("payload") or {}
    if not details.get("phone"):
        return
    lead = intake.LeadIn.model_validate(
        {**details, "lead_id": passed.get("lead_id"), "source": passed.get("from") or "unknown",
         "opted_in": details.get("opted_in")}
    )
    intake.receive_lead(kit.engine, lead, Settings.from_env().provider)


async def _list_leads(args: dict) -> dict:
    from app import lead_list

    wanted = lead_list.LeadFilter.model_validate(args)
    message = kit.sync(lambda s: lead_list.list_leads(s, wanted))
    return {"message": message, "filter": wanted.model_dump()}  # the page filters its table with this


class WhatsAppKit(AgentKit):
    """The shared kit, plus: the owner's chat can answer from the lead data."""

    def system_prompt(self, s: Session, use_draft: bool = False) -> tuple[str, int]:
        from app import assistant

        text, version = super().system_prompt(s, use_draft)
        question = s.scalar(select(self.m.ChatMessage.content).where(self.m.ChatMessage.role == "user")
                            .order_by(self.m.ChatMessage.id.desc()).limit(1))
        return f"{text}\n\n{assistant.lead_data(s, question or '')}", version


spec = AgentSpec(
    agent_id="whatsapp",
    service=SERVICE_NAME,
    name="WhatsApp Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[Action(name="list_leads", handler=_list_leads, params=LeadFilter, description="Show, filter, find or count the WhatsApp leads by status, language, name or phone number. Read only. Use it when the owner asks to show or filter leads. If the owner types only a person's name or number, run it with that as search."), draft_action(lambda: kit, name="save_message_draft", kind="whatsapp_message", description="Save a WhatsApp message as a draft for approval. Nothing is sent.", params=MessageDraft, title=lambda a: f"WhatsApp ({a['language']})", noun="Message")],
    tools=["interakt_or_gallabox"],
    on_received=_lead_received,
    reply_schema=OwnerReply,
    detect_triggers=False,  # this chat is the owner's; what leads write is checked in services/flow.py
)
kit = WhatsAppKit(spec, Base)
