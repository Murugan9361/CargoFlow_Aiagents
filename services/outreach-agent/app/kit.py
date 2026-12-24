"""This service's chat, handoffs, settings and key store (shared agent kit).

The Outreach chat is the app's standard agent chat panel, as for every agent. Every message goes through the
Outreach tools (app.services.chat_engine and chat_tools), the same operations the 11 tabs run:

- no key: the chat says so plainly (HTTP 409 "No API key is set for the Outreach Agent") and does nothing. There is
  no mock mode and no canned reply. The model is OpenRouter only (AgentSpec.providers).
- with the agent's key: the model is called first, so a bad key, no credits or a rate limit shows up as a plain
  message and never as a made-up answer. The answer itself is built by code from the database (see _OutreachFirst):
  yes/confirm runs the waiting change, no/cancel drops it, and everything else goes to the Outreach tools. A change
  comes back as a card that waits for "confirm" (or "cancel"). The model cannot skip the action or claim it ran.
  Every reply ends with 2 to 4 suggestion buttons built by code from the state.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from cargoflow_shared.agent_kit import Action, AgentKit, AgentSpec
from cargoflow_shared.agent_kit.schemas import AgentReply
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


class OutreachReply(AgentReply):
    """The standard reply, plus the buttons the panel shows under it."""

    follow_ups: list[str] = Field(default_factory=list, description="Two to four next steps, set by code.")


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
    """Wraps the chat model: whatever it answers, the user's message goes to the matching Outreach operation, and
    the model's own text and cards are dropped (what the database says is the answer)."""

    def __init__(self, inner: llm.LLMProvider) -> None:
        self.inner = inner
        self.name, self.model, self.is_mock = inner.name, inner.model, inner.is_mock

    async def ping(self) -> None:
        await self.inner.ping()

    async def account(self) -> dict[str, Any] | None:
        reader = getattr(self.inner, "account", None)
        return await reader() if reader else None

    async def _buttons(self) -> list[str]:
        """2 to 4 suggestions from the real state, never from the model."""
        from app.services import chat_engine

        if not _runner:
            return list(chat_engine.DEFAULT_BUTTONS)
        return await asyncio.to_thread(chat_engine.suggestions, _runner[0])

    async def complete(self, *, system: str, messages: Sequence[Any], schema: type, max_tokens: int) -> llm.Completion:
        from app.services import chat_engine

        done = await self.inner.complete(system=system, messages=messages, schema=schema, max_tokens=max_tokens)
        reply = done.parsed
        if getattr(reply, "handover_required", False):
            return done
        text = next((str(m["content"]) for m in reversed(messages) if m.get("role") == "user"), "").strip()
        update: dict[str, Any] = {"cards": [], "action": None}
        if chat_engine.is_yes(text):
            update |= {"action": {"name": CONFIRM, "args": {}}, "summary": "Running the change you confirmed."}
        elif chat_engine.is_no(text):
            update |= {"action": {"name": CANCEL, "args": {}}, "summary": "Cancelling the waiting change."}
        elif _runner:
            summary, cards = await asyncio.to_thread(chat_engine.respond, _runner[0], text[:500])
            update |= {"summary": summary, "cards": chat_engine.panel_cards(cards)}
        else:
            update["summary"] = chat_engine.HELP
        update["follow_ups"] = await self._buttons()
        parsed = type(reply).model_validate(reply.model_dump() | update)
        return replace(done, parsed=parsed)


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
    on_received=on_received,
    reply_schema=OutreachReply,
    providers=("openrouter",),
    require_key=True,
    default_max_tokens=600,
)
kit = AgentKit(spec, Base, provider_factory=_provider)
