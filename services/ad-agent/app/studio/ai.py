"""The single place the studio calls an AI. With no key stored it writes from templates."""
import json
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.studio import wording

PROMPT = """You write social media ads. Return exactly three concepts named emotional, practical and urgent,
each in English, Tamil and Hindi (Devanagari). Headline under 40 characters, primary text under 125,
button label one to three words. Mention the product and the brand. State nothing as fact that is not in
approved_facts: no numbers, prices, discounts, guarantees, superlatives, deadlines, and no medical,
financial or legal promises. The brand is a service company the reader can contact:
never describe a product as made, owned or sold by the brand (not "<brand> laptops"). Follow the tone and length in the brief."""


async def write_concepts(brief: dict[str, Any], kit: Any) -> tuple[list[wording.Concept], str]:
    """Returns the concepts and their source: 'mock' (template text) or 'live'."""
    if kit is None:
        return wording.template_concepts(brief), "mock"
    provider = await kit.db(kit.make_provider)
    if provider.is_mock:
        return wording.template_concepts(brief), "mock"
    if reason := await kit.db(kit.cap_reason):
        raise RuntimeError(reason)
    done = await provider.complete(
        system=PROMPT,
        messages=[{"role": "user", "content": json.dumps(brief, ensure_ascii=False)}],
        schema=wording.Concepts,
        max_tokens=4000,
    )
    await run_in_threadpool(kit.sync, lambda s: kit.record_usage(s, provider, done.usage, None))
    return done.parsed.concepts, "live"
