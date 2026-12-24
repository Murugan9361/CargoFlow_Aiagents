"""The single place the studio calls an AI. With no key stored it writes from templates."""
import json
import re
import logging
from typing import Any

from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.llm.providers import ProviderError, build_provider

from app import config
from app.studio import data, wording

log = logging.getLogger(__name__)

PROMPT = """You write social media ads. Return exactly three concepts named emotional, practical and urgent,
each in English, Tamil and Hindi (Devanagari). Headline under 40 characters, primary text under 125,
button label one to three words. Mention the product. The brand is the client company
being advertised; if it is empty, write as "we" and name no company. State nothing as fact that is not in
approved_facts: no numbers, prices, discounts, guarantees, superlatives, deadlines, and no medical,
financial or legal promises. The brand is a service company the reader can contact:
never describe a product as made, owned or sold by the brand (not "<brand> laptops"). Follow the tone and length in the brief. If the brief has english_ad, the Tamil and Hindi of every
concept must translate it faithfully, keeping its wit.
Make every headline witty and particular to this product: wordplay, a playful question or a vivid picture,
in the spirit of "Your laptops have a flight to catch." or "Who's got this one?". No flat openings such as
Enhance, Elevate, Discover, Unlock, Experience or Don't miss out. The English button label is "WhatsApp us".
Be bold and unexpected: take a creative risk, like a sharp human copywriter and never like a brochure. The three
concepts must be three genuinely different ideas, not one idea reworded. Draw on a twist on a familiar phrase,
the product speaking or acting like a person, a tiny vivid scene, a contrast, or a playful dare. A headline of
two short beats, such as "Make waves. Move barrels.", reads best on the poster. Avoid empty words such as
solutions, quality, premium, best, seamless, reliable, trusted, world-class, journey, partner or leading.
When the brief has no english_ad, write the Tamil and Hindi as a native copywriter would: natural, spoken and
witty in their own right, not word for word."""


async def write_concepts(brief: dict[str, Any], kit: Any) -> tuple[list[wording.Concept], str]:
    """Returns the concepts and their source: 'mock' (template text) or 'live'."""
    if kit is None:
        return wording.template_concepts(brief), "mock"
    provider = await kit.db(kit.make_provider)
    max_tokens = 4000
    if provider.is_mock:
        # No key stored in Settings: use OPENAI_API_KEY from infra/.env when there is one.
        if (key := config.openai_key()) is None:
            return wording.template_concepts(brief), "mock"
        provider = build_provider("openai", config.OPENAI_TEXT_MODEL, key)
        max_tokens = 16000  # a reasoning model spends part of this thinking before it answers
    if reason := await kit.db(kit.cap_reason):
        raise RuntimeError(reason)
    done = await provider.complete(
        system=PROMPT,
        messages=[{"role": "user", "content": json.dumps(brief, ensure_ascii=False)}],
        schema=wording.Concepts,
        max_tokens=max_tokens,
    )
    await run_in_threadpool(kit.sync, lambda s: kit.record_usage(s, provider, done.usage, None))
    return done.parsed.concepts, "live"


READ = """A customer asks for an advertisement. Give product: the thing or service to advertise, as a short
name in English (at most five words, no company name), or an empty string if the message names none.
Give domain: the id of the closest business area from the list."""


class Request(BaseModel):
    product: str
    domain: str


async def read_request(message: str, kit: Any) -> dict[str, str] | None:
    """The product named in a chat message, for names that are in no list. None without a real AI."""
    if kit is None:
        return _plain_read(message)
    try:
        provider = await kit.db(kit.make_provider)
        if provider.is_mock or await kit.db(kit.cap_reason):
            return _plain_read(message)
        areas = {k: d["names"]["english"] for k, d in data.domains().items() if d["products"]}
        for attempt in (1, 2):  # a dropped connection is common enough to try once more
            try:
                done = await provider.complete(
                    system=READ,
                    messages=[{"role": "user", "content": json.dumps({"message": message, "areas": areas}, ensure_ascii=False)}],
                    schema=Request,
                    max_tokens=200,
                )
                break
            except ProviderError as exc:
                if attempt == 2 or "reached" not in str(exc):  # only a dropped connection is worth repeating
                    raise
        await run_in_threadpool(kit.sync, lambda s: kit.record_usage(s, provider, done.usage, None))
    except Exception:
        log.exception("reading the request failed")
        return _plain_read(message)
    product = " ".join(done.parsed.product.split())[:60]
    if not product:
        return None
    domain = done.parsed.domain if done.parsed.domain in areas else "sales_marketing"
    # A listed product keeps its own domain and its written ad.
    for k, d in data.domains().items():
        if listed := next((p for p in d["products"] if p.lower() == product.lower()), None):
            return {"product": listed, "domain": domain if listed in data.domains()[domain]["products"] else k}
    return {"product": product, "domain": domain, "custom_product": product}


_ASKING = (
    r"(?:advertisement|advert|ad|poster)s?\s+(?:for|of|about)\s+(?:my|our|the|a|an)?\s*(?P<a>[\w][\w &'-]{1,50})",
    r"(?:generate|make|create|build|design|write)\s+(?:me\s+)?(?:a|an|the)?\s*(?P<a>[\w][\w &'-]{1,40}?)\s+(?:advertisement|advert|ad|poster)s?\b",
)


def _plain_read(message: str) -> dict[str, str] | None:
    """Without an AI: the words after 'ad for ...' or before 'advertisement' are taken as the product."""
    text = " ".join(message.lower().split())
    for pattern in _ASKING:
        if found := re.search(pattern, text):
            product = re.sub(r"\b(?:please|now|in english|in tamil|in hindi)\b.*$", "", found["a"]).strip(" .,!?")
            if product and product not in ("an", "a", "ad", "new"):
                return {"product": product[:60], "custom_product": product[:60]}
    return None
