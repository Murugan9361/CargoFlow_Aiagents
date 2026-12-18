"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path

from pydantic import BaseModel, Field

from cargoflow_shared.agent_kit import Action, ActionError, AgentKit, AgentSpec

from app.config import SERVICE_NAME
from app.db import Base



class StartRun(BaseModel):
    city: str | None = Field(
        default=None, description="Chennai, Tuticorin, Mumbai or Nhava Sheva. Needed for a real web search."
    )


async def start_run(args: dict) -> dict:
    """The same run the 'Run research now' button starts."""
    from app.main import runner
    from app.services.runner import AgentOff, InvalidCity, NotConfigured, RunInProgress

    try:
        run = await runner.start("chat", city=args.get("city"))
    except (NotConfigured, InvalidCity) as exc:
        raise ActionError(str(exc)) from None
    except AgentOff:
        raise ActionError("The Research Agent is switched off. Turn it on from the Agents page.") from None
    except RunInProgress:
        raise ActionError("A research run is already in progress.") from None
    note = " (made-up development data)" if run.adapter_mode == "mock" else ""
    return {"run_id": run.id, "mode": run.adapter_mode,
            "message": f"Research run #{run.id} started in {run.adapter_mode} mode{note}. Companies appear on the page as they are found."}  # fmt: skip


spec = AgentSpec(
    agent_id="research",
    service=SERVICE_NAME,
    name="Research Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name="start_run",
            description="Start a research run that finds freight companies and adds them to the page.",
            handler=start_run,
            params=StartRun,
            refreshes=["research"],
        )
    ],
    tools=["apollo_search", "vibe_prospecting", "web_company_search"],
)
kit = AgentKit(spec, Base)
