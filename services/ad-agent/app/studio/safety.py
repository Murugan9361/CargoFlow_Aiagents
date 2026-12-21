"""Claim safety and length checks. Deliberately strict: a false claim is a legal risk."""
import re
import unicodedata

from app.studio import data

_BANNED = {
    "price": r"₹|\$|\brs\.?\s?\d|\binr\b|\busd\b|\brupees?\b|ரூபாய்|रुपय|रुपए",
    "discount": r"\b(discounts?|cheap(est)?|free|save|savings?|offer price|lowest)\b|தள்ளுபடி|இலவச|छूट|मुफ़्त|मुफ्त|सबसे सस्ता",
    "guarantee": r"\b(guarantee[ds]?|assured|warranty|risk[- ]free|certified|award[- ]winning)\b|உத்தரவாத|गारंटी|गारण्टी",
    "superlative": r"\b(best|fastest|number one|no\.\s?1)\b|#1|சிறந்த|सर्वश्रेष्ठ|सबसे (अच्छा|तेज़)",
    "promise": r"\b(cures?|heals?|returns?|profits?|approval|approved loans?|win your case|always|never fails?)\b|குணப்படுத்|லாபம்|इलाज|मुनाफ़ा|मुनाफा",
    "scarcity": r"\b(limited (time|offer|stock)|last chance|hurry|only today)\b",
}
_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in _BANNED.items()}


def violations(text: str, approved: list[str], product: str) -> list[str]:
    """Reasons this text is unsafe. Approved facts and the product's own name are allowed."""
    for allowed in [*approved, product]:
        text = text.replace(allowed, " ")
    found = [name for name, pattern in _PATTERNS.items() if pattern.search(text)]
    if re.search(r"\d", text):
        found.append("unapproved number")
    return found


def length(text: str) -> int:
    return len(unicodedata.normalize("NFC", text))


def length_problems(copy: dict[str, str]) -> list[str]:
    limits = data.platforms()["ad"]
    return [f"{field} is over {limit} characters" for field, limit in limits.items() if length(copy[field]) > limit]


def platform_problems(platform: str, poster_type: str, text: str) -> list[str]:
    rule = data.platforms()["platforms"][platform]
    problems = []
    if length(text) > rule["max_text"]:
        problems.append(f"{rule['name']} allows {rule['max_text']} characters, this has {length(text)}")
    if poster_type not in rule.get("poster_types", [poster_type]):
        problems.append(f"{rule['name']} takes only: {', '.join(rule['poster_types'])}")
    return problems
