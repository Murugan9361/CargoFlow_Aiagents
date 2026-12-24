"""The agent's own model reads what the owner typed in the chat. It does nothing else.

The model is called with the Research Agent's own stored key (the provider and model come from the
agent settings and shared/config/llm_models.json, never from code). It gets the owner's own messages
and a fixed instruction: no company records, contacts, knowledge files or earlier answers. It says
what to search for ({organisation_type, place, city, count, missing}) or gives general advice. The
search and every check on a company stay in code, so nothing the model says becomes a fact.
With no key the chat says so and returns nothing. When a call fails (no credits, a bad key, a provider that is down) the
failure is explained in plain words (app/modelerr.py) and the chat works in basic mode (app/modelstate.py): plain requests
are read by fixed rules, and nothing that needs the model is invented.
"""

import logging
import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from cargoflow_shared.llm import providers as llm

from app import brain, intent, modelerr, modelstate
from app.brief import complete, from_message, place_of, requirements_in, usual_category
from app.config import ModelSettings
from app.timing import timed

log = logging.getLogger(__name__)

MESSAGES = 6  # how many of the owner's latest messages are sent
CHARACTERS = 1000  # per message

NO_KEY = "No API key set for the Research Agent"

INSTRUCTION = """You read messages from the owner of a lead research tool that works for any place in the world.
Answer about the LATEST message only. Earlier messages are background: take a detail from them only when the
latest message is a short reply that supplies or changes that detail, such as a city name or a number on its own.
A latest message that names a new kind of organisation or a new place is a new request.
Answer in JSON with these fields:
- intent: "search" if they want organisations found or checked, "help" if they ask for advice about research,
  "approve_all" to approve and send every verified lead, "approve_selected" to approve only some (give "rows"),
  "reject" to reject some (give "rows"), "send_to_outreach" if they say the data is ready to send or want it sent to
  the Outreach Agent without a clear approval, "show_ready" to list what is ready, "cancel" to cancel the run,
  "change_count" to change how many, else "other". You never send anything: you only say what they meant.
- rows: the row numbers (from 1) they named for approve_selected or reject, else [].
- organisation_type: the kind of organisation in a few plain English words, plural, at most 32 characters,
  such as "hospitals". No city in it. Give the usual name of the category, not the owner's description:
  exactly one category, never "colleges or schools". "where students study" is "colleges", "somewhere to stay" is "hotels",
  "tech institutes" or "technical institutes" is "engineering colleges".
  null if they named none.
- place: a neighbourhood, area or landmark inside a larger place, spelled as the owner wrote it. null if none.
- city: the city, district, region or country to search, spelled exactly as the owner wrote it, in any language.
  null if they named none. Never guess one, and never replace it with another: a neighbourhood alone is a place,
  not a city.
- count: how many organisations they asked for, or null if they gave no number. Never invent one.
- missing: the names among "organisation_type", "city", "count" that the owner has not given yet.
- exclude: words that rule an organisation out, only if the owner said so.
- answer: for "help" only, at most 80 words of general advice about how to search.
Never name a real company or organisation, and never state an address, phone number, email, website, price or other
fact about one. You have not searched anything and you have verified nothing."""

# A contact detail or a link in advice would look like a finding, so such advice is not shown.
_FACT = re.compile(r"https?://|www\.|\S+@\S+|\d[\d\s-]{7,}\d")

Field = Literal["organisation_type", "place", "city", "count"]


class Understanding(BaseModel):
    """What the model understood. Validated here, then checked again in code before anything runs."""

    intent: Literal[
        "search", "research", "help", "other", "question", "approve_all", "approve_selected", "reject",
        "send_to_outreach", "show_ready", "cancel", "change_count",
    ]
    rows: list[int] = []
    organisation_type: str | None = None
    place: str | None = None
    city: str | None = None
    count: int | None = None
    missing: list[Field] = []
    exclude: list[str] | None = None
    answer: str | None = None


def _prompt(said: list[str]) -> str:
    """The owner's messages with the newest one marked: without the replies, the model cannot tell."""
    earlier = "".join(f"- {text}\n" for text in said[:-1])
    background = f"Earlier messages:\n{earlier}\n" if earlier else ""
    return f"{background}LATEST message:\n{said[-1] if said else ''}"


def explain(exc: llm.ProviderError) -> str:
    """A clear, safe reason a model call failed, with what to do next. Never holds the key or the reply body."""
    return modelerr.from_exception(exc).message


def failed(exc: llm.ProviderError) -> modelerr.ModelFailure:
    """A model failure, remembered when it will last, so the next messages go to basic mode instead of waiting again."""
    failure = modelerr.from_exception(exc)
    modelstate.record(failure)
    return failure


def basic_reply(failure: modelerr.ModelFailure) -> str:
    """What the chat says when the model failed: the plain reason, and what still works."""
    if not failure.lasting:
        return failure.message
    return (f"{failure.message} I am running in basic mode: plain requests such as “find 10 hospitals in a city” still run "
            f"with code-only extraction, but I cannot answer free-form questions.")


class ModelReader:
    """Stands where the chat expects an AI provider. Reads the message with the agent's own model,
    then builds the reply itself from what the model understood."""

    is_mock = False

    def __init__(
        self,
        provider: llm.LLMProvider,
        *,
        order_reply: Callable[[dict[str, Any]], dict[str, Any]],
        websites: Callable[[str], list[str]],
        tool_model: Any = None,
    ) -> None:
        self._provider = provider
        self._tool_model = tool_model
        self.name, self.model = provider.name, provider.model
        self._order_reply = order_reply
        self._websites = websites

    async def complete(
        self, *, system: str, messages: Sequence[llm.Message], schema: type[BaseModel], max_tokens: int
    ) -> llm.Completion:
        if self._tool_model is not None and brain.SESSION.get() is not None:
            # The chat: fixed rules, then the model with tools, then code builds the words (app/brain.py).
            spoken = [m["content"][:CHARACTERS] for m in messages if m["role"] == "user"][-MESSAGES:]
            reply, usage = await brain.Brain(self._tool_model, order_reply=self._order_reply, websites=self._websites).reply(spoken)
            return llm.Completion(schema.model_validate(reply), usage)
        # `system` holds the agent's context and knowledge base. It is deliberately not sent.
        said = [m["content"][:CHARACTERS] for m in messages if m["role"] == "user"][-MESSAGES:]
        # Approving, rejecting and sending are read by fixed rules first: no model call, and a rate limit never
        # stops "approve all". A message that is a complete research order is a search, whatever else it says.
        stated = from_message(said[-1]) if said else None
        researching = bool(stated and complete(stated))
        if said and not researching and (decision := intent.classify(said[-1])):
            return llm.Completion(schema.model_validate(self._decide(decision)), llm.Usage())
        # A message that already says what, where and (optionally) how many is read by code: no model call,
        # and a city that is in the message is never asked for again.
        if stated and complete(stated) and not stated.get("websites"):
            stated["what"] = usual_category(stated["what"])
            return llm.Completion(schema.model_validate(self._order_reply(stated)), llm.Usage())
        try:
            with timed("model.understand", model=self.model):
                reply = await self._provider.complete(
                    system=INSTRUCTION,
                    messages=[{"role": "user", "content": _prompt(said)}],
                    schema=Understanding,
                    max_tokens=min(max_tokens, ModelSettings.from_env().max_tokens),
                )
        except llm.ProviderError as exc:
            failure = failed(exc)  # the retries for 429 and 5xx already happened, under app/modelerr.py's rules
            log.warning("model call failed: %s (%s)", failure.kind, failure.detail)
            return llm.Completion(schema.model_validate({"summary": basic_reply(failure)}), llm.Usage())
        modelstate.clear()
        return llm.Completion(schema.model_validate(self._reply(reply.parsed, said)), reply.usage)

    def _reply(self, read: Understanding, said: list[str]) -> dict[str, Any]:
        # Whatever the model wrote, a vague phrase becomes the name a website would use: "tech institutes" is
        # "engineering colleges". Websites are matched on that name, so this decides whether anything is confirmed.
        kind = usual_category(read.organisation_type or "")
        if read.intent in intent.APPROVAL_INTENTS:
            return self._decide(self._validated(read, said[-1]))
        if read.intent in ("search", "research", "change_count") and not kind and intent.APPROVAL_WORD.search(said[-1]):
            # "send them", "approve" and the like are never a search.
            return {"summary": intent.ASK}
        if read.intent in ("search", "research", "change_count"):
            order: dict[str, Any] = {}
            if kind:
                order["what"] = kind
            # Only a place and websites the owner actually typed: the model must not add any.
            typed = " ".join(said).casefold()
            said_it = typed.replace(",", "")
            spoken = [v.strip() for v in (read.place, read.city) if v and v.strip().casefold().replace(",", "") in said_it]
            if spoken:
                order |= place_of(", ".join(spoken))
            if websites := self._websites(said[-1]):
                order["websites"] = websites
            if read.exclude:
                order["exclude"] = read.exclude[:10]
            if read.count and read.count > 0 and re.search(rf"\b{read.count}\b", typed):
                order["limit"] = read.count
            if require := requirements_in(said[-1]):
                order["require"] = require
            return self._order_reply(order)
        if intent.APPROVAL_WORD.search(said[-1]):
            return {"summary": intent.ASK}
        answer = (read.answer or "").strip()
        if read.intent == "help" and answer and not _FACT.search(answer):
            return {"summary": f"AI advice, not verified: {answer[:600]}"}
        return {
            "summary": "I can search for any kind of organisation, anywhere in the world. "
            "Tell me what to look for and where."
        }

    def _validated(self, read: Understanding, said: str) -> intent.Decision:
        """What the model said, as the same validated structure the fixed rules produce. The model may only ask
        for an approval the owner's own words contain: a casual "looks good" shows the approval card, it never sends."""
        wanted = read.intent
        if wanted in ("approve_all", "approve_selected") and not re.search(r"\b(approve|send|push|forward)\b", said, re.I):
            wanted = "send_to_outreach"
        try:
            return intent.Decision(intent=wanted, rows=[n for n in read.rows if 0 < n <= 500][:100])  # type: ignore[arg-type]
        except ValueError:
            return intent.Decision(intent="send_to_outreach")

    def _decide(self, decision: intent.Decision) -> dict[str, Any]:
        """The reply for an approval message: the real work is the action, which reads the run's real state."""
        return {"summary": "Checking the run.", "action": {"name": "decide_run", "args": decision.model_dump()}}

    async def ping(self) -> None:
        try:
            await self._provider.ping()
        except llm.ProviderError as exc:
            raise failed(exc) from None
        modelstate.clear()

    async def account(self) -> dict[str, Any] | None:
        """Credits and limits when the provider reports them (OpenRouter's key information), else None."""
        reader = getattr(self._tool_model, "account", None)
        return await reader() if reader else None
