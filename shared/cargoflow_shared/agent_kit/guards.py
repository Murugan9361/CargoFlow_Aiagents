"""Rules enforced in code, so they do not depend on the model following its prompt."""

import re
from typing import Any

HANDOVER_TEXT = "Handoff to salesperson"

# English is covered well. The Tamil and Hindi words are UNVERIFIED by a native speaker.
_TRIGGERS: dict[str, re.Pattern[str]] = {
    "asks_price": re.compile(
        r"\b(price|prices|pricing|cost|costs|quote|quotation|rate|rates|how much|charges?|fees?|discount)\b"
        r"|₹|விலை|கட்டணம்|कीमत|दाम|रेट",
        re.I,
    ),
    "asks_demo": re.compile(r"\b(demo|demonstration|walk[- ]?through|trial)\b|டெமோ|डेमो", re.I),
    "asks_contract": re.compile(
        r"\b(contract|agreement|mou|terms and conditions|sign up|signature)\b|ஒப்பந்தம்|अनुबंध|करार", re.I
    ),
    "asks_person": re.compile(
        r"\b(talk to|speak to|connect me|call me)\b|\b(human|real person|salesperson|manager|representative)\b"
        r"|மனிதர்|ஆள்|इंसान|व्यक्ति",
        re.I,
    ),
    "upset": re.compile(
        r"\b(angry|upset|annoyed|complain\w*|terrible|worst|useless|fraud|cheat\w*|waste of time|not happy|spam)\b"
        r"|கோபம்|ஏமாற்று|गुस्सा|धोखा",
        re.I,
    ),
}
_PRICE = re.compile(
    r"(₹|\bRs\.?|\bINR\b|\bUSD\b|\$)\s?\d|\d[\d,.]*\s?(rupees|lakhs?|crores?|INR|USD|per\s?kg|/\s?kg|per container)",
    re.I,
)


_PRICE_ANY = re.compile(
    r"(₹|\bRs\.?|\bINR\b|\bUSD\b|\$)\s?[\d][\d,.]*|\d[\d,.]*\s?(rupees|lakhs?|crores?|INR|USD|per\s?kg|/\s?kg|per container)",
    re.I,
)


def detect_triggers(text: str) -> list[str]:
    """The hand-over triggers found in what the lead wrote, most specific first."""
    return [name for name, pattern in _TRIGGERS.items() if pattern.search(text)]


def strip_prices(text: str) -> str:
    """A lead's own words with any amount taken out: the agent must not repeat a price either."""
    return _PRICE_ANY.sub("[amount removed]", text)


def contains_price(value: Any) -> bool:
    """True if any string inside a reply (nested lists and dicts included) states a price."""
    if isinstance(value, str):
        return bool(_PRICE.search(value))
    if isinstance(value, dict):
        return any(contains_price(v) for v in value.values())
    if isinstance(value, list):
        return any(contains_price(v) for v in value)
    return False
