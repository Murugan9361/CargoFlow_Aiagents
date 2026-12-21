"""OpenAI reads what the owner typed in the chat. It does nothing else.

The model gets the owner's own messages and a fixed instruction: no company records, contacts,
knowledge files or earlier answers. It says what to search for, or gives general advice. The search
and every check on a company stay with the fixed rules, so nothing the model says becomes a fact.
Without OPENAI_ENABLED=true and OPENAI_API_KEY, past the daily limit or when a call fails, the fixed rules read the message.
"""

import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from cargoflow_shared.llm import providers as llm

from app.brief import requirements_in

log = logging.getLogger(__name__)

MESSAGES = 6  # how many of the owner's latest messages are sent
CHARACTERS = 1000  # per message
ANSWER_TOKENS = 500
DAILY_TOKENS = 50_000
TIMEOUT_SECONDS = 20.0

INSTRUCTION = """You read messages from the owner of a lead research tool that works for India only.
Answer about the LATEST message only. Earlier messages are background: take a detail from them only when the
latest message is a short reply that supplies or changes that detail, such as a city name on its own. A latest
message that names a new kind of organisation or a new place is a new request.
Answer in JSON with these fields:
- intent: "search" if they want organisations found or checked, "help" if they ask for advice about research, else "other".
- what: the kind of organisation in a few plain English words, plural, at most 32 characters,
  such as "hospitals". No city in it. Give the usual name of the category, not the owner's description:
  Exactly one category, never "colleges or schools". "where students study" is "colleges", "somewhere to stay" is "hotels", "where people eat" is "restaurants".
- city: the Indian city, spelled exactly as the owner wrote it. null if they named none.
  Never guess one.
- exclude: words that rule an organisation out, only if the owner said so.
- area: a neighbourhood or locality inside the city, spelled as the owner wrote it, or null.
- radius_km: the distance in km if they gave one, or null.
- limit: how many they asked for, or null.
- answer: for "help" only, at most 80 words of general advice about how to search.
Never name a real company or organisation, and never state an address, phone number, email, website, price or other
fact about one. You have not searched anything and you have verified nothing."""

# A contact detail or a link in advice would look like a finding, so such advice is not shown.
_FACT = re.compile(r"https?://|www\.|\S+@\S+|\d[\d\s-]{7,}\d")


class Understanding(BaseModel):
    intent: Literal["search", "help", "other"]
    what: str | None = None
    city: str | None = None
    area: str | None = None
    radius_km: float | None = None
    exclude: list[str] | None = None
    limit: int | None = None
    answer: str | None = None


def enabled() -> bool:
    """A key alone never causes a paid call: it also has to be switched on."""
    return os.environ.get("OPENAI_ENABLED", "").strip().lower() == "true"


def api_key() -> str:
    return os.environ.get("OPENAI_API_KEY", "").strip()


def model_name() -> str:
    return os.environ.get("OPENAI_MODEL", "").strip() or llm.models_for("openai")[-1]


def daily_token_limit() -> int:
    raw = os.environ.get("OPENAI_DAILY_TOKEN_LIMIT", "").strip()
    return int(raw) if raw.isdigit() else DAILY_TOKENS


def _prompt(said: list[str]) -> str:
    """The owner's messages with the newest one marked: without the replies, the model cannot tell."""
    earlier = "".join(f"- {text}\n" for text in said[:-1])
    background = f"Earlier messages:\n{earlier}\n" if earlier else ""
    return f"{background}LATEST message:\n{said[-1] if said else ''}"


class OpenAIReader:
    """Stands where the chat expects an AI provider, and builds the reply itself from what the model understood."""

    name = "openai"
    is_mock = False

    def __init__(
        self,
        key: str,
        *,
        order_reply: Callable[[dict[str, Any]], dict[str, Any]],
        rules: Callable[[list[str], type[BaseModel]], Mapping[str, Any]],
        websites: Callable[[str], list[str]],
        used_up: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model_name()
        self._key = key
        self._order_reply = order_reply
        self._rules = rules
        self._websites = websites
        self._used_up = used_up
        self._transport = transport

    async def complete(
        self, *, system: str, messages: Sequence[llm.Message], schema: type[BaseModel], max_tokens: int
    ) -> llm.Completion:
        # `system` holds the agent's context and knowledge base. It is deliberately not sent.
        said = [m["content"][:CHARACTERS] for m in messages if m["role"] == "user"][-MESSAGES:]
        if self._used_up:
            return self._fallback(said, schema, "Today's OpenAI limit is used up")
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                reply = await llm.OpenAIProvider(self.model, self._key, client=client, attempts=2).complete(
                    system=INSTRUCTION,
                    messages=[{"role": "user", "content": _prompt(said)}],
                    schema=Understanding,
                    max_tokens=min(max_tokens, ANSWER_TOKENS),
                )
        except llm.ProviderError as exc:
            # The text names the HTTP status at most: never the key or the reply body.
            log.warning("openai call failed: %s", exc)
            reason = "The OpenAI usage limit was reached" if "429" in str(exc) else str(exc)
            return self._fallback(said, schema, reason)
        return llm.Completion(schema.model_validate(self._reply(reply.parsed, said)), reply.usage)

    def _reply(self, read: Understanding, said: list[str]) -> dict[str, Any]:
        what = " ".join((read.what or "").split()).casefold()
        if read.intent == "search" and what:
            order: dict[str, Any] = {"what": what}
            # Only a city and websites the owner actually typed: the model must not add any.
            typed = " ".join(said).casefold()
            for key, value in (("city", read.city), ("area", read.area)):
                if value and value.strip().casefold() in typed:
                    order[key] = value.strip()
            if read.radius_km:
                order["radius_km"] = min(25.0, max(0.2, read.radius_km))
            if websites := self._websites(said[-1]):
                order["websites"] = websites
            if read.exclude:
                order["exclude"] = read.exclude[:10]
            if read.limit and read.limit > 0:
                order["limit"] = read.limit
            if require := requirements_in(said[-1]):
                order["require"] = require
            return self._order_reply(order)
        answer = (read.answer or "").strip()
        if read.intent == "help" and answer and not _FACT.search(answer):
            return {"summary": f"AI advice, not verified: {answer[:600]}"}
        return {
            "summary": "I can search for a kind of organisation in an Indian city. "
            "For example: find hotels in Chennai."
        }

    def _fallback(self, said: list[str], schema: type[BaseModel], reason: str) -> llm.Completion:
        reply = dict(self._rules(said, schema))
        reply["summary"] = f"{reason}, so fixed rules read your message. {reply['summary']}"
        return llm.Completion(schema.model_validate(reply), llm.Usage())

    async def ping(self) -> None:
        return None


class RulesReader:
    """The free fallback: fixed rules that read the owner's messages. No network."""

    name = "mock"
    model = "mock"
    is_mock = True

    def __init__(self, rules: Callable[[list[str], type[BaseModel]], Mapping[str, Any]]) -> None:
        self._rules = rules

    async def complete(
        self, *, system: str, messages: Sequence[llm.Message], schema: type[BaseModel], max_tokens: int
    ) -> llm.Completion:
        said = [m["content"] for m in messages if m["role"] == "user"][-MESSAGES:]
        words = len(said[-1].split()) if said else 0
        return llm.Completion(schema.model_validate(self._rules(said, schema)), llm.Usage(words, words))

    async def ping(self) -> None:
        return None
