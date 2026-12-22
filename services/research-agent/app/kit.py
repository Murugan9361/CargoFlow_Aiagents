"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from cargoflow_shared.agent_kit import Action, ActionError, AgentSpec

from app.brief import SearchBrief, websites_in
from app.config import SERVICE_NAME
from app.db import Base
from app.handoff import ResearchKit
from app.services.progress import DEFAULT_COUNT



class StartRun(BaseModel):
    city: str | None = Field(default=None, description="An Indian city. Needed for a real web search.")
    what: str | None = Field(
        default=None, description="The kind of organisation, such as colleges, hospitals or hotels. Empty means logistics companies."
    )
    exclude: list[str] = Field(default_factory=list, description="Words that rule an organisation out.")
    websites: list[str] = Field(default_factory=list, description="Websites the owner gave, to check instead of searching.")
    limit: int | None = Field(default=None, description="How many to save, 50 at most.")
    area: str | None = Field(default=None, description="A neighbourhood inside the city, such as Adyar.")
    radius_km: float | None = Field(default=None, description="How far from the area or city centre to look.")
    require: list[str] = Field(default_factory=list, description="Save only if website, email or phone is known.")


async def start_run(args: dict) -> dict:
    """The same run the 'Run research now' button starts."""
    from app.main import runner
    from app.services.runner import AgentOff, InvalidCity, NotConfigured, RunInProgress

    brief = None
    if args.get("what"):
        keys = ("what", "exclude", "websites", "limit", "area", "radius_km", "require")
        try:
            brief = SearchBrief(**{k: args[k] for k in keys if args.get(k)})
        except ValidationError as exc:
            raise ActionError("; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())) from None
    try:
        run = await runner.start("chat", city=args.get("city"), brief=brief)
    except (NotConfigured, InvalidCity) as exc:
        raise ActionError(str(exc)) from None
    except AgentOff:
        raise ActionError("The Research Agent is switched off. Turn it on from the Agents page.") from None
    except RunInProgress:
        raise ActionError("A research run is already in progress.") from None
    return {"run_id": run.id, "mode": run.adapter_mode,
            "message": f"Research run #{run.id} started. Organisations appear on the page as each step finishes."}  # fmt: skip


def order_reply(order: dict[str, Any]) -> dict[str, Any]:
    """Ask for what is missing, or start the run. Used by the fixed rules and by OpenAI alike."""
    what, area = order.get("what"), order.get("area")
    if not what:
        where = f" near {area}" if area else ""
        return {"summary": f"What kind of organisation should I look for{where}? For example: hospitals, hotels or colleges."}
    if area and not order.get("city"):
        return {"summary": f"Which city is {area} in? For example: Chennai."}
    if not order.get("city") and not order.get("websites"):
        return {"summary": f"Which Indian city should I search for {what}? For example: find {what} in Chennai."}
    # No number given: the default is used and the chat says so. A count is never asked for.
    defaulted = not order.get("limit") and not order.get("websites")
    if defaulted:
        order = {**order, "limit": DEFAULT_COUNT}
    radius = f" within {order['radius_km']:g} km of" if order.get("radius_km") else (" near" if area else " in")
    where = f"{radius} {area + ', ' if area else ''}{order['city']}" if order.get("city") else " on the websites you gave"
    note = f" You gave no number, so I used the default of {DEFAULT_COUNT}. Say another number to change it." if defaulted else ""
    return {
        "summary": f"Looking for {order['limit'] if order.get('limit') else ''} {what}{where}.{note}".replace("  ", " "),
        "action": {"name": "start_run", "args": order},
    }


spec = AgentSpec(
    agent_id="research",
    service=SERVICE_NAME,
    name="Research Agent",
    # The owner orders searches here: "cost accountants" or "managers" is not a request for a salesperson.
    detect_triggers=False,
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name="start_run",
            description="Start a research run that finds companies or organisations and adds them to the page.",
            handler=start_run,
            params=StartRun,
            refreshes=["research"],
        )
    ],
    tools=["apollo_search", "vibe_prospecting", "web_company_search"],
)
kit = ResearchKit(spec, Base, order_reply=order_reply, websites=websites_in)
