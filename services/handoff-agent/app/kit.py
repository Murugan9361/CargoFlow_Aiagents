"""This service's chat, handoff, settings and key store (shared agent kit), plus the handoff actions."""

from pathlib import Path
from typing import Any

from cargoflow_shared.agent_kit import Action, ActionError, AgentKit, AgentSpec
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app import service
from app.config import SERVICE_NAME
from app.db import Base


def lead_from_pass(p: dict[str, Any]) -> service.LeadIn:
    """Builds the lead from the pass that reached the inbox. Whatever the sender did not give stays empty."""
    body = p.get("payload") or {}
    return service.LeadIn(
        lead_id=p["lead_id"],
        company=body.get("company"),
        contact=body.get("contact") or {},
        city=body.get("city"),
        state=body.get("state"),
        score=body.get("score"),
        score_reasons=body.get("score_reasons") or body.get("reasons") or [],
        pains=body.get("pains") or [],
        recording_link=body.get("recording_link"),
        next_step=body.get("next_step") or p.get("reason"),
        language=body.get("language") if body.get("language") in ("en", "ta") else "en",
    )


async def on_received(p: dict[str, Any], correlation_id: str | None) -> None:
    """A lead arrived from the Qualifier or an escalation: assign it at once. Asking twice is harmless."""
    try:
        data = lead_from_pass(p)
    except ValidationError:
        return  # left "waiting" in the inbox for a person
    await run_in_threadpool(service.assign, kit, data, handoff_id=p.get("handoff_id"), correlation_id=correlation_id)


async def assign_lead(args: dict[str, Any]) -> dict[str, Any]:
    try:
        data = service.LeadIn.model_validate(args)
    except ValidationError:
        raise ActionError("I need at least the lead id to assign a lead.") from None
    result = await run_in_threadpool(service.assign, kit, data)
    who = result["owner"] or result["team"] + " team queue"
    again = " This lead was already assigned, nothing changed." if result["already_assigned"] else ""
    return {
        "message": f"Assigned to {who}. Call due {result['deadline_at']}.{again}",
        "assignment": result,
    }


spec = AgentSpec(
    agent_id="handoff",
    service=SERVICE_NAME,
    name="Handoff Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name="assign_lead",
            description=(
                "Give a qualified lead to a salesperson. Pick the team, set the call deadline, hold a demo slot, "
                "write the brief and the Slack alert (mock). Give only facts the user stated. Leave anything unknown "
                "empty. Never put a price or an invented name in it."
            ),
            handler=assign_lead,
            params=service.LeadIn,
            refreshes=["assignments"],
        )
    ],
    tools=["crm", "slack", "calendar"],
    on_received=on_received,
    detect_triggers=False,
)
kit = AgentKit(spec, Base)
