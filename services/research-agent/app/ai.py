"""The agent's own model reads what the owner typed in the chat. It does nothing else.

The model is called with the Research Agent's own stored key (the provider and model come from the
agent settings and shared/config/llm_models.json, never from code). It gets the owner's own messages
and a fixed instruction: no company records, contacts, knowledge files or earlier answers. It says
what to search for ({organisation_type, place, city, count, missing}) or gives general advice. The
search and every check on a company stay in code, so nothing the model says becomes a fact.
There is no fallback: with no key, or when the call fails, the chat says so and returns nothing.
"""

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from cargoflow_shared.llm import providers as llm

from app.brief import place_of, requirements_in, usual_category
from app.timing import timed

log = logging.getLogger(__name__)

MESSAGES = 6  # how many of the owner's latest messages are sent
CHARACTERS = 1000  # per message
ANSWER_TOKENS = 500
# A rate limit usually clears in seconds: wait and try again here, so the owner is not asked to.
RATE_LIMIT_WAITS = (3.0, 8.0)

NO_KEY = "No API key set for the Research Agent"

INSTRUCTION = """You read messages from the owner of a lead research tool that works for India only.
Answer about the LATEST message only. Earlier messages are background: take a detail from them only when the
latest message is a short reply that supplies or changes that detail, such as a city name or a number on its own.
A latest message that names a new kind of organisation or a new place is a new request.
Answer in JSON with these fields:
- intent: "search" if they want organisations found or checked, "help" if they ask for advice about research, else "other".
- organisation_type: the kind of organisation in a few plain English words, plural, at most 32 characters,
  such as "hospitals". No city in it. Give the usual name of the category, not the owner's description:
  exactly one category, never "colleges or schools". "where students study" is "colleges", "somewhere to stay" is "hotels",
  "tech institutes" or "technical institutes" is "engineering colleges".
  null if they named none.
- place: a neighbourhood, area or landmark inside a city, such as "Adyar", spelled as the owner wrote it. null if none.
- city: the Indian city, spelled exactly as the owner wrote it. null if they named none. Never guess one: "Adyar"
  alone is a place, not a city.
- count: how many organisations they asked for, or null if they gave no number. Never invent one.
- missing: the names among "organisation_type", "city", "count" that the owner has not given yet.
- exclude: words that rule an organisation out, only if the owner said so.
- radius_km: the distance in km if they gave one, or null.
- answer: for "help" only, at most 80 words of general advice about how to search.
Never name a real company or organisation, and never state an address, phone number, email, website, price or other
fact about one. You have not searched anything and you have verified nothing."""

# A contact detail or a link in advice would look like a finding, so such advice is not shown.
_FACT = re.compile(r"https?://|www\.|\S+@\S+|\d[\d\s-]{7,}\d")

Field = Literal["organisation_type", "place", "city", "count"]


class Understanding(BaseModel):
    """What the model understood. Validated here, then checked again in code before anything runs."""

    intent: Literal["search", "help", "other"]
    organisation_type: str | None = None
    place: str | None = None
    city: str | None = None
    count: int | None = None
    missing: list[Field] = []
    radius_km: float | None = None
    exclude: list[str] | None = None
    answer: str | None = None


def _prompt(said: list[str]) -> str:
    """The owner's messages with the newest one marked: without the replies, the model cannot tell."""
    earlier = "".join(f"- {text}\n" for text in said[:-1])
    background = f"Earlier messages:\n{earlier}\n" if earlier else ""
    return f"{background}LATEST message:\n{said[-1] if said else ''}"


def explain(exc: llm.ProviderError) -> str:
    """A clear, safe reason a model call failed. Never holds the key or the reply body."""
    if isinstance(exc, llm.ProviderAuthError):
        return "The Research Agent's API key was rejected: it is invalid or has no access. Check the key in the agent settings."
    if "429" in str(exc):
        return "The model provider's rate limit was reached. Wait a minute and send the message again."
    return f"The model could not be reached: {exc}"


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
    ) -> None:
        self._provider = provider
        self.name, self.model = provider.name, provider.model
        self._order_reply = order_reply
        self._websites = websites

    async def complete(
        self, *, system: str, messages: Sequence[llm.Message], schema: type[BaseModel], max_tokens: int
    ) -> llm.Completion:
        # `system` holds the agent's context and knowledge base. It is deliberately not sent.
        said = [m["content"][:CHARACTERS] for m in messages if m["role"] == "user"][-MESSAGES:]
        for wait in (*RATE_LIMIT_WAITS, None):
            try:
                with timed("model.understand", model=self.model):
                    reply = await self._provider.complete(
                        system=INSTRUCTION,
                        messages=[{"role": "user", "content": _prompt(said)}],
                        schema=Understanding,
                        max_tokens=min(max_tokens, ANSWER_TOKENS),
                    )
                break
            except llm.ProviderError as exc:
                if wait is not None and "429" in str(exc) and not isinstance(exc, llm.ProviderAuthError):
                    log.info("rate limited; trying again in %ss", wait)
                    await asyncio.sleep(wait)
                    continue
                log.warning("model call failed: %s", exc)
                raise llm.ProviderError(explain(exc)) from None
        return llm.Completion(schema.model_validate(self._reply(reply.parsed, said)), reply.usage)

    def _reply(self, read: Understanding, said: list[str]) -> dict[str, Any]:
        # Whatever the model wrote, a vague phrase becomes the name a website would use: "tech institutes" is
        # "engineering colleges". Websites are matched on that name, so this decides whether anything is confirmed.
        kind = usual_category(read.organisation_type or "")
        if read.intent == "search":
            order: dict[str, Any] = {}
            if kind:
                order["what"] = kind
            # Only a place and websites the owner actually typed: the model must not add any.
            typed = " ".join(said).casefold()
            said_it = typed.replace(",", "")
            spoken = [v.strip() for v in (read.place, read.city) if v and v.strip().casefold().replace(",", "") in said_it]
            if spoken:
                order |= place_of(", ".join(spoken))
            if read.radius_km:
                order["radius_km"] = min(25.0, max(0.2, read.radius_km))
            if websites := self._websites(said[-1]):
                order["websites"] = websites
            if read.exclude:
                order["exclude"] = read.exclude[:10]
            if read.count and read.count > 0 and re.search(rf"\b{read.count}\b", typed):
                order["limit"] = read.count
            if require := requirements_in(said[-1]):
                order["require"] = require
            return self._order_reply(order)
        answer = (read.answer or "").strip()
        if read.intent == "help" and answer and not _FACT.search(answer):
            return {"summary": f"AI advice, not verified: {answer[:600]}"}
        return {
            "summary": "I can search for a kind of organisation in an Indian city. "
            "For example: find 10 hotels in Chennai."
        }

    async def ping(self) -> None:
        try:
            await self._provider.ping()
        except llm.ProviderError as exc:
            raise llm.ProviderError(explain(exc)) from None
