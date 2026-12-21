"""Reads a plain request in English, Tamil or Hindi. Words to look for come from the data files."""
import re
from typing import Any

from app.studio import data


def language_of(text: str) -> str:
    if any("\u0b80" <= c <= "\u0bff" for c in text):
        return "tamil"
    if any("\u0900" <= c <= "\u097f" for c in text):
        return "hindi"
    return "english"


def _has(text: str, word: str) -> bool:
    word = word.lower()
    if word.isascii():
        return re.search(rf"(?<![a-z]){re.escape(word)}s?(?![a-z])", text) is not None
    return word in text


_LANGUAGE_WORDS = {"english": ("english", "ஆங்கில", "अंग्रेज़ी", "अंग्रेजी"), "tamil": ("tamil", "தமிழ்", "तमिल"), "hindi": ("hindi", "இந்தி", "हिंदी", "हिन्दी")}


def understand(message: str, domain: str | None = None) -> dict[str, Any]:
    """Only what the message actually says."""
    text = " ".join(message.lower().split())
    words = data.i18n(language_of(message))["words"]
    found: dict[str, Any] = {}
    domains = data.domains()

    named = [(p, d) for d, v in domains.items() for p in v["products"] if _has(text, p.lower()) or _has(text, p.lower().rstrip("s"))]
    if named:
        # The longest product name wins, preferring the domain already chosen.
        longest = max(len(p) for p, _ in named)
        best = [(p, d) for p, d in named if len(p) == longest]
        product, its_domain = next(((p, d) for p, d in best if d == domain), best[0])
        found |= {"product": product, "domain": its_domain}
    for domain_id, d in domains.items():
        if any(_has(text, w) for w in [*d["names"].values(), *d["keywords"]]):
            if not named or found["product"] in d["products"]:
                found["domain"] = domain_id
                break

    for language in data.LANGUAGES:  # keywords of every language, since people mix them
        w = data.i18n(language)["words"]
        for season, keys in w["seasons"].items():
            if any(_has(text, k) for k in keys):
                found.setdefault("season", season)
                found.setdefault("poster_type", "festival")
        for poster_type, keys in w["types"].items():
            if any(_has(text, k) for k in keys) and found.get("poster_type") in (None, "festival"):
                found["poster_type"] = poster_type

    for platform, rule in data.platforms()["platforms"].items():
        short = platform.split("_")[0]
        if rule["name"].lower() in text or (len(short) > 1 and _has(text, short)):
            found["channel"] = platform
            break
    if any(_has(text, k) for k in words["urgent"]):
        found["tone"] = "urgent"
    elif _has(text, "emotional"):
        found["tone"] = "emotional"
    if any(_has(text, k) for k in words["only"]):
        if chosen := [lang for lang, keys in _LANGUAGE_WORDS.items() if any(k in text for k in keys)]:
            found["languages"] = chosen
    return found


def follow_up(message: str) -> dict[str, bool]:
    text = message.lower()
    words = data.i18n(language_of(message))["words"]
    return {key: any(_has(text, k) for k in words[key]) for key in ("shorter", "urgent", "picture")}


def missing(slots: dict[str, Any]) -> tuple[str, list[dict[str, str]]] | None:
    """The one thing to ask next, with two to four choices from the data files."""
    domains = data.domains()
    language = slots["reply_language"]
    t = data.i18n(language)
    if not slots.get("domain"):
        ready = sorted((d for d in domains.values() if d["products"]), key=lambda d: -len(d["products"]))
        return "domain", [{"value": d["id"], "label": d["names"][language]} for d in ready[:4]]
    d = domains[slots["domain"]]
    if not slots.get("product") or slots["product"] not in [*d["products"], slots.get("custom_product")]:
        return "product", [{"value": p, "label": p} for p in d["products"][:4]]
    if not slots.get("poster_type"):
        return "poster_type", [{"value": k, "label": t["poster_types"][k]} for k in ("product", "launch", "festival", "tips")]
    if slots["poster_type"] == "festival" and not slots.get("season"):
        return "season", [{"value": k, "label": t["seasons"][k]} for k in ("pongal", "diwali", "christmas", "monsoon")]
    return None
