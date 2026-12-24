"""Ad copy in English, Tamil and Hindi from one OpenAI call.

generate_ad_copy(product, audience, tone) returns
{"en": {...}, "ta": {...}, "hi": {...}, "meta": {...}} where each language has headline, tagline, body and
call_to_action. The answer is asked for as JSON only, then checked: required keys, the length limits from
platforms.json, and no invented prices, numbers, guarantees or claims. A failed check is retried once with
the problems listed, then raised as CopyError. Tamil and Hindi are always marked needs_native_review.
"""
import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any

from app import config, openai_client

log = logging.getLogger(__name__)
LANGUAGES = ("en", "ta", "hi")
FIELDS = ("headline", "tagline", "body", "call_to_action")
TAGLINE_MAX = 60
MOCK_LABEL = "template text (mock mode)"

SYSTEM = """You are an award-winning advertising copywriter: bold, witty, instantly memorable.
Write ONE ad for the product, in three languages: English (en), Tamil (ta) and Hindi (hi).

Make it very creative and very catchy:
- The headline is a hook, not a description: a surprising twist, a clever play on words, a vivid image or a
  rhythm that sticks (think short, punchy, say-it-out-loud). Never start with the product name plus "is".
- The tagline is a second beat that pays off the headline. The body adds ONE sensory or emotional picture
  for the audience, in a sentence or two. The call_to_action is an energetic verb phrase.
- Match the requested tone exactly and speak to the audience in their own voice.
- Tamil and Hindi are written fresh by a native copywriter with natural, spoken, local flavour. They are NOT
  word-for-word translations, and they use Tamil and Devanagari script, not English letters.

Hard rules:
- Do not invent facts. No prices, discounts, percentages, numbers, statistics, awards, guarantees, warranties,
  "best/number one" claims, health or medical claims, or delivery promises. Only what the product name implies.
- Respect the length limits (in characters) given in the request.
- Answer with a single JSON object and nothing else, in exactly this shape:
{"en": {"headline": "", "tagline": "", "body": "", "call_to_action": ""},
 "ta": {"headline": "", "tagline": "", "body": "", "call_to_action": ""},
 "hi": {"headline": "", "tagline": "", "body": "", "call_to_action": ""}}"""

# Words that make a claim the product facts do not support (English, Tamil, Hindi).
CLAIMS = re.compile(
    r"guarantee|warrant|money[- ]?back|risk[- ]?free|clinically|scientifically|proven|certified|award|"
    r"no\.? ?1\b|number one|#1|best (in|of|ever)|world'?s (best|first)|cure|lifetime|"
    r"உத்தரவாதம்|वारंटी|गारंटी|गारण्टी|प्रमाणित",
    re.IGNORECASE,
)
MONEY = re.compile(r"[$€£₹%]|\b(rs|inr|usd|eur)\b\.?|ரூபாய்|रुपये|रुपए|प्रतिशत|சதவீதம்", re.IGNORECASE)


class CopyError(Exception):
    """The copy could not be made. The message is safe to show the user."""


def limits() -> dict[str, int]:
    ad = json.loads((Path(__file__).parent / "platforms.json").read_text(encoding="utf-8"))["ad"]
    return {"headline": ad["headline"], "tagline": TAGLINE_MAX, "body": ad["primary_text"], "call_to_action": ad["cta"]}


def _digits(text: str) -> set[str]:
    return {c for c in text if unicodedata.category(c) == "Nd"}


def validate(copy: Any, inputs: str = "") -> list[str]:
    """Everything wrong with the copy, as short messages. Empty means it passes."""
    if not isinstance(copy, dict):
        return ["the answer is not a JSON object"]
    problems: list[str] = []
    cap = limits()
    allowed = _digits(inputs)
    for lang in LANGUAGES:
        entry = copy.get(lang)
        if not isinstance(entry, dict):
            problems.append(f"{lang}: missing")
            continue
        for field in FIELDS:
            text = entry.get(field)
            if not isinstance(text, str) or not text.strip():
                problems.append(f"{lang}.{field}: missing or empty")
                continue
            if len(text) > cap[field]:
                problems.append(f"{lang}.{field}: {len(text)} characters, the limit is {cap[field]}")
            if CLAIMS.search(text):
                problems.append(f"{lang}.{field}: makes a guarantee or claim that was not given")
            if MONEY.search(text):
                problems.append(f"{lang}.{field}: mentions a price, discount or percentage")
            if _digits(text) - allowed:
                problems.append(f"{lang}.{field}: contains a number that was not in the brief")
    return problems


def _request(product: str, audience: str, tone: str, problems: list[str]) -> list[dict[str, str]]:
    cap = limits()
    brief = (
        f"Product: {product}\nAudience: {audience}\nTone: {tone}\n"
        f"Length limits in characters: headline {cap['headline']}, tagline {cap['tagline']}, "
        f"body {cap['body']}, call_to_action {cap['call_to_action']}."
    )
    if problems:
        brief += "\n\nYour last answer was rejected for these reasons. Fix them all:\n- " + "\n- ".join(problems)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": brief}]


def _finish(copy: dict[str, Any], mock: bool) -> dict[str, Any]:
    result: dict[str, Any] = {lang: {f: copy[lang][f].strip() for f in FIELDS} for lang in LANGUAGES}
    for lang in ("ta", "hi"):
        result[lang]["needs_native_review"] = True
    result["meta"] = {"mock": mock, "label": MOCK_LABEL if mock else None, "model": None if mock else config.OPENAI_TEXT_MODEL}
    return result


def _mock(product: str, audience: str, tone: str) -> dict[str, Any]:
    name = product.strip()[: limits()["headline"] - 12].strip()
    copy = {
        "en": {"headline": f"Meet {name}", "tagline": f"Made for {audience}"[:TAGLINE_MAX], "body": f"A {tone} hello from {name}.", "call_to_action": "Learn more"},
        "ta": {"headline": name, "tagline": "மாதிரி உரை", "body": "இது மாதிரி விளம்பர உரை.", "call_to_action": "மேலும் அறிக"},
        "hi": {"headline": name, "tagline": "नमूना पाठ", "body": "यह नमूना विज्ञापन पाठ है।", "call_to_action": "और जानें"},
    }
    return _finish(copy, mock=True)


def generate_ad_copy(product: str, audience: str, tone: str) -> dict[str, Any]:
    product, audience, tone = (s.strip() for s in (product, audience, tone))
    if not (product and audience and tone):
        raise CopyError("Product, audience and tone are all needed.")
    if config.mock_mode():
        log.warning("OPENAI_API_KEY is not set: ad copy is %s", MOCK_LABEL)
        return _mock(product, audience, tone)
    inputs = f"{product} {audience} {tone}"
    problems: list[str] = []
    for attempt in (1, 2):
        try:
            answer = openai_client.post(
                "/chat/completions",
                {"model": config.OPENAI_TEXT_MODEL, "messages": _request(product, audience, tone, problems),
                 "response_format": {"type": "json_object"}},
            )
            copy = json.loads(answer["choices"][0]["message"]["content"])
        except openai_client.OpenAIError as exc:
            raise CopyError(str(exc)) from None
        except (ValueError, KeyError, IndexError, TypeError):
            problems = ["the answer was not valid JSON"]
            continue
        problems = validate(copy, inputs)
        if not problems:
            return _finish(copy, mock=False)
        log.warning("ad copy rejected (attempt %s): %s", attempt, "; ".join(problems))
    raise CopyError("The ad copy did not pass the checks twice: " + "; ".join(problems[:4]))
