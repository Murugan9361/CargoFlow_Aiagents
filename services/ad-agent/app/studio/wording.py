"""Brief -> three concepts -> scores -> best in three languages with two alternates -> checks."""
from typing import Any

from pydantic import BaseModel, Field

from app.studio import data, safety

NAMES = ("emotional", "practical", "urgent")


class Copy(BaseModel):
    headline: str = Field(min_length=1, max_length=100)
    primary_text: str = Field(min_length=1, max_length=300)
    cta: str = Field(min_length=1, max_length=30)


class Concept(BaseModel):
    name: str
    english: Copy
    tamil: Copy
    hindi: Copy


class Concepts(BaseModel):
    concepts: list[Concept] = Field(min_length=3, max_length=3)


class UnsafeCopy(Exception):
    pass


def brief(domain: str, product: str, poster_type: str, season: str | None, channel: str, tone: str, length: str, brand: str = "") -> dict[str, Any]:
    d = data.domains()[domain]
    approved = data.approved_facts(product)
    return {
        "brand": brand,  # the client company the ad is for; empty prints no name
        "audience": f"Businesses and people interested in {d['names']['english'].lower()}",
        "goal": "Get the customer to send a message",
        "offer": approved if poster_type == "offer" else [],
        "approved_facts": approved,
        "domain": d["names"]["english"],
        "domain_id": domain,
        "regulated": d["risk"] == "regulated",
        "product": product,
        "poster_type": poster_type,
        "season": season,
        "tone": tone,
        "channel": channel,
        "length": length,
    }


def template_concepts(b: dict[str, Any]) -> list[Concept]:
    """Mock mode: wording from the i18n files."""
    short = b["length"] == "shorter"

    def copy(language: str, name: str) -> Copy:
        t = data.i18n(language)
        words = {"product": b["product"], "brand": b["brand"]}
        c = t["concepts"][name]
        headline = c["headline"].format(**words)
        if b["season"]:
            headline = f"{t['seasons'][b['season']]}!"
        if short or safety.length(headline) > data.platforms()["ad"]["headline"]:
            headline = c["short_headline"].format(**words)[: data.platforms()["ad"]["headline"]]
        primary = c["short_primary_text" if short else "primary_text"].format(**words)
        # A price, date or opening is only ever the approved sentence, word for word.
        extra = b["approved_facts"][0] if b["approved_facts"] and b["poster_type"] in ("offer", "event", "hiring", "testimonial") else ""
        if extra:
            primary = f"{extra} {primary}" if safety.length(f"{extra} {primary}") <= 125 else extra
        if language == "english":
            headline = headline[:1].upper() + headline[1:]
        return Copy(headline=headline, primary_text=primary, cta=c["cta"])

    return [Concept(name=n, **{lang: copy(lang, n) for lang in data.LANGUAGES}) for n in NAMES]


_SCRIPTS = {"tamil": ("\u0b80", "\u0bff"), "hindi": ("\u0900", "\u097f")}


def score(concept: Concept, b: dict[str, Any]) -> dict[str, int]:
    copies = {lang: getattr(concept, lang).model_dump() for lang in data.LANGUAGES}
    text = {lang: " ".join(c.values()) for lang, c in copies.items()}
    in_script = all(any(low <= ch <= high for ch in text[lang]) for lang, (low, high) in _SCRIPTS.items())
    unsafe = any(safety.violations(t, b["approved_facts"], b["product"]) for t in text.values())
    return {
        "clarity": 5 - sum(1 for c in copies.values() if safety.length_problems(c)),
        "benefit": 5 if b["product"].lower() in text["english"].lower() else 3,
        "brand_fit": 5 if b["brand"] in text["english"] else 3,
        "language_quality": 5 if in_script else 2,
        "claim_safety": 0 if unsafe else 5,
    }


def choose(concepts: list[Concept], b: dict[str, Any]) -> dict[str, Any]:
    """Drops every concept below 5 for claim safety, then takes the best (the asked tone wins ties)."""
    scored = [(c, score(c, b)) for c in concepts]
    safe = [(c, s) for c, s in scored if s["claim_safety"] == 5]
    if not safe:
        raise UnsafeCopy("Every concept failed the claim safety check")
    safe.sort(key=lambda cs: sum(cs[1].values()) + (cs[0].name == b["tone"]), reverse=True)

    def entry(c: Concept, s: dict[str, int]) -> dict[str, Any]:
        return {"name": c.name, "scores": s, **{lang: getattr(c, lang).model_dump() for lang in data.LANGUAGES}}

    return {
        "best": entry(*safe[0]),
        "alternates": [entry(*cs) for cs in safe[1:3]],
        "dropped": [c.name for c, s in scored if s["claim_safety"] < 5],
    }
