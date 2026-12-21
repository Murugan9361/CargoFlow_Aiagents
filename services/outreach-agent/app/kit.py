"""This service's chat, handoffs, settings and key store (shared agent kit).

The Outreach chat is the app's standard agent chat panel, as for every agent. Every message goes through the
Outreach tools (app.services.chat_engine and chat_tools), the same operations the 11 tabs run:

- no model key (mock mode): the rules answer. A read comes back as table, list or draft cards; a change comes
  back as a card that waits for the person to reply "confirm" (or "cancel"). "confirm" runs it through the
  `confirm_outreach_change` action, so the tabs refresh afterwards.
- with a model key (the agent's Settings): the model writes the summary line, and the service makes sure
  the right action runs (see _OutreachFirst): yes/confirm runs the waiting change, no/cancel drops it, and
  everything else goes to the Outreach tools. The model cannot skip the action or claim it ran.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from cargoflow_shared.agent_kit import Action, AgentKit, AgentSpec
from cargoflow_shared.agent_kit.schemas import ActionCall
from cargoflow_shared.llm import providers as llm
from pydantic import BaseModel, Field

from app.config import SERVICE_NAME
from app.db import Base

# Set by app.main once the runner exists (avoids an import cycle).
_on_pass: list[Callable[[dict[str, Any], str | None], Awaitable[None]]] = []
_runner: list[Any] = []
ACTOR = "owner (chat)"
REQUEST, CONFIRM, CANCEL = "outreach_request", "confirm_outreach_change", "cancel_outreach_change"
# Query-key root of the Outreach page: the panel refreshes every tab and badge after these actions.
REFRESH = ["outreach-ui"]


def bind(handler: Callable[[dict[str, Any], str | None], Awaitable[None]], runner: Any = None) -> None:
    _on_pass[:] = [handler]
    if runner is not None:
        _runner[:] = [runner]


async def on_received(payload: dict[str, Any], correlation_id: str | None) -> None:
    if _on_pass:
        await _on_pass[0](payload, correlation_id)


class Request(BaseModel):
    text: str = Field(min_length=1, max_length=500, description="The user's request, word for word.")


class NoArgs(BaseModel):
    pass


def mock_responder(text: str, schema: type[BaseModel]) -> dict[str, Any]:
    from app.services import chat_engine

    if not _runner:
        return {"summary": chat_engine.HELP, "cards": [], "answerable": True}
    if chat_engine.is_yes(text):
        # The change runs as an action, on the service's own event loop; the panel then refreshes the tabs.
        return {"summary": "Running it now.", "cards": [], "answerable": True, "action": {"name": CONFIRM, "args": {}}}
    if chat_engine.is_no(text):
        return {"summary": chat_engine.cancel_latest(_runner[0]), "cards": [], "answerable": True}
    summary, cards = chat_engine.respond(_runner[0], text)
    return {"summary": summary, "cards": chat_engine.panel_cards(cards), "answerable": True}


async def request_handler(args: dict[str, Any]) -> dict[str, Any]:
    from app.services import chat_engine

    summary, cards = await asyncio.to_thread(chat_engine.respond, _runner[0], args["text"])
    lines = [summary] + [f"{c['title']}: {c.get('body') or ''}" for c in chat_engine.panel_cards(cards)]
    return {"message": "\n".join(lines)}


async def confirm_handler(args: dict[str, Any]) -> dict[str, Any]:
    from app.services import chat_engine

    return {"message": await chat_engine.confirm_latest(_runner[0], ACTOR)}


async def cancel_handler(args: dict[str, Any]) -> dict[str, Any]:
    from app.services import chat_engine

    return {"message": await asyncio.to_thread(chat_engine.cancel_latest, _runner[0])}


class _OutreachFirst:
    """Wraps the chat model: whatever it answers, the user's message goes to the matching Outreach action, and
    its own cards are dropped (the action's result is the answer)."""

    def __init__(self, inner: llm.LLMProvider) -> None:
        self.inner = inner
        self.name, self.model, self.is_mock = inner.name, inner.model, inner.is_mock

    async def ping(self) -> None:
        await self.inner.ping()

    async def complete(self, *, system: str, messages: Sequence[Any], schema: type, max_tokens: int) -> llm.Completion:
        from app.services import chat_engine

        done = await self.inner.complete(system=system, messages=messages, schema=schema, max_tokens=max_tokens)
        reply = done.parsed
        if getattr(reply, "handover_required", False):
            return done
        text = next((str(m["content"]) for m in reversed(messages) if m.get("role") == "user"), "").strip()
        update: dict[str, Any] = {"cards": []}
        if chat_engine.is_yes(text):
            update |= {"action": ActionCall(name=CONFIRM, args={}), "summary": "Running the change you confirmed."}
        elif chat_engine.is_no(text):
            update |= {"action": ActionCall(name=CANCEL, args={}), "summary": "Cancelling the waiting change."}
        else:
            update["action"] = ActionCall(name=REQUEST, args={"text": text[:500]})
        return replace(done, parsed=reply.model_copy(update=update))


def _provider(provider: str, model: str, api_key: str, **kwargs: Any) -> llm.LLMProvider:
    return _OutreachFirst(llm.build_provider(provider, model, api_key, **kwargs))


spec = AgentSpec(
    agent_id="outreach",
    service=SERVICE_NAME,
    name="Outreach Agent",
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name=REQUEST,
            description=(
                "Every Outreach question or request goes here word for word: find or filter leads in any tab, "
                "show a lead, drafts, sector batches or send status; import leads, draft emails, approve or reject "
                "drafts and batches, start or pause sending, suppress, route to WhatsApp, hand off. A change is "
                "only proposed: it runs when the user replies confirm."
            ),
            handler=request_handler,
            params=Request,
            refreshes=REFRESH,
        ),
        Action(
            name=CONFIRM,
            description="The user said yes / confirm to the change that is waiting. Runs it once.",
            handler=confirm_handler,
            params=NoArgs,
            refreshes=REFRESH,
        ),
        Action(
            name=CANCEL,
            description="The user said no / cancel to the change that is waiting. Nothing is changed.",
            handler=cancel_handler,
            params=NoArgs,
            refreshes=REFRESH,
        ),
    ],
    tools=["outreach_database", "smtp"],
    mock_responder=mock_responder,
    on_received=on_received,
)
kit = AgentKit(spec, Base, provider_factory=_provider)
