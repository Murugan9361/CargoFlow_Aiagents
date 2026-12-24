"""Is this name an organisation at all? Decided in code, before a row is saved or shown.

A page heading ("Hospitals", "Asia", "Email addresses"), a list title ("Top 10 hospitals in <place>"), the kind of
organisation searched for, a place, or the search text itself is not an organisation. An organisation named only
by a list needs one piece of evidence beyond its name: its own website, an address, or the place on its entry.
Whatever is rejected here is counted in the funnel as "not an organisation" and is never listed as a row.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import brief as brief_
from app import geo, request
from app.brief import SearchBrief
from app.services import general, verify

PREFIX = "not an organisation"
# An address on a list entry: a street word, a postcode, or a phone number.
_ADDRESS = re.compile(
    r"(?i)\b(?:road|rd|street|st|avenue|ave|lane|nagar|colony|cross|main|sector|block|plot|bypass|highway|salai|"
    r"puram|pet|layout|extension|floor|opp|opposite|behind|near|no\.?\s?\d+)\b|\b\d{5,6}\b|\+?\d[\d\s().-]{7,}\d"
)


@lru_cache
def _config() -> dict[str, Any]:
    data = json.loads(Path(__file__).parents[1].joinpath("non_names.json").read_text(encoding="utf-8"))
    return {
        "generic": frozenset(data["generic"]),
        "regions": frozenset(data["regions"]),
        "articles": [re.compile(p, re.I) for p in data["article_patterns"]],
    }


def _forms(word: str) -> set[str]:
    return {word, request.singular(word), request.plural(word)}


def _kind_words(brief: SearchBrief) -> set[str]:
    out: set[str] = set()
    for term in general.terms(brief.what, brief.local_terms):
        for word in verify.words(term).split():
            out |= _forms(word)
    return out


def _filler() -> set[str]:
    config = brief_._filler_config()
    return {w for w in (*config["trailing"], *config["anywhere"]) if " " not in w}


def not_an_organisation(
    name: str | None, *, brief: SearchBrief, city: str | None, query: str = "", listed: bool = False, ranked: bool = False,
    has_site: bool = False, has_address: bool = False, evidence_text: str = "",
) -> str | None:
    """Why this name is not an organisation ("not an organisation: ..."), or None if it may be one.

    `listed`: it comes from a list, ranking or directory and has no website of its own that was read.
    `ranked`: it comes from a published ranking, which is about the place, so its entry needs no place text.
    `has_site` / `has_address`: the organisation's own website, or an address, was found for it."""
    text = " ".join((name or "").split())
    if not text:
        return f"{PREFIX}: it has no name"
    words = verify.words(text).split()
    if not words or all(w.isdigit() for w in words):
        return f"{PREFIX}: the name is only a number"
    config = _config()
    flat = " ".join(words)
    if any(p.search(text) for p in config["articles"]):
        return f"{PREFIX}: the name is a list or article title"

    kind = _kind_words(brief)
    places = general.place_words(brief, city) | {w for n in (brief.area, *brief.also_areas, city) if n for w in verify.words(n).split()}
    place_phrase_words = {w for r in config["regions"] for w in r.split()} if flat in config["regions"] or all(
        w in {x for r in config["regions"] for x in r.split()} for w in words) else set()
    generic = config["generic"] | _filler()
    asked = set(verify.words(query).split())
    distinct = [w for w in words if not (w.isdigit() or w in generic or _forms(w) & (kind | places) or w in place_phrase_words
                                        or _forms(w) & {x for x in generic})]

    if not distinct:
        only_kind = all(w in generic or _forms(w) & kind or w.isdigit() for w in words) and any(_forms(w) & kind for w in words)
        only_place = all(w in generic or _forms(w) & places or w in place_phrase_words or w.isdigit() for w in words) \
            and any((_forms(w) & places) or w in place_phrase_words for w in words)
        kind_and_place = any(_forms(w) & kind for w in words) and any(_forms(w) & places for w in words)
        if kind_and_place and has_site and not any(w in generic for w in words):
            return None  # "<Place> Hospital" with its own website read: the site says what it is
        if flat == " ".join(verify.words(query).split()) or (asked and set(words) <= asked and len(words) > 2):
            return f"{PREFIX}: the name is the search text"
        if only_kind and not only_place:
            return f"{PREFIX}: the name is only the kind of organisation"
        if only_place or geo.country_code(text, typos=False):
            return f"{PREFIX}: the name is a place"
        return f"{PREFIX}: the name is page text, not an organisation"
    if geo.country_code(text, typos=False) and len(words) <= 3:
        return f"{PREFIX}: the name is a place"
    if general._is_slogan(text, [k for k in general.terms(brief.what, brief.local_terms) if k], brief.places(city)):
        return f"{PREFIX}: the name is a list or article title"

    if listed and not (has_site or has_address):
        entry = evidence_text.casefold().replace(text.casefold(), " ")
        place_named = any(w in verify.words(entry).split() for w in places if len(w) > 2)
        if not ranked and not (place_named or _ADDRESS.search(entry)):
            return f"{PREFIX}: nothing but its name says it is an organisation here (no website, address or place)"
    return None
