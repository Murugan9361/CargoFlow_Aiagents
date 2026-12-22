"""Verification for any kind of organisation. Fixed rules, no AI, no cost.

The same promise as app/services/verify.py: only what is written on the organisation's own website
is saved. An organisation is Enriched when its name, that it is the kind asked for, the city (if one
was asked for) and a contact detail are all confirmed. With its name and only a mention of the kind,
it is saved as "Needs review" for a person to decide.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from app import cities
from app.adapters.web.fetch import Page, Site
from app.adapters.web.rules import _ABOUT_OTHERS, _IS, _NAME, _NEGATED, _WE, _belongs_to, _clean, _sentences
from app.brief import SearchBrief
from app.services import contacts, verify

_LEGAL_ENDINGS = {"pvt", "private", "ltd", "limited", "llp", "inc", "p", "opc"}
# Words ending in "ics" that are not plurals.
_NOT_PLURAL = ("logistics", "electronics", "plastics", "physics", "ceramics", "graphics", "robotics", "analytics")
# Words of a page heading or advertisement, which never identify one organisation.
_FILLER_WORDS = frozenset(
    {"in", "of", "at", "for", "to", "a", "an", "our", "your", "near", "me", "book", "now", "online"}
)
_LISTING = re.compile(r"\bwe (?:are|run|provide|offer)\b[^.]{0,60}\b(directory|marketplace|listing)\b", re.I)
# What a directory says of itself. A hospital's "doctor directory" or a seller on a marketplace is not one.
_DIRECTORY = re.compile(
    r"(?i)\b(?:business|company|companies|logistics|suppliers?|manufacturers?|b2b|trade|industry)[ -]directory\b"
    r"|\b(?:list|add|submit|claim) your (?:[\w-]+ ){0,2}(?:company|business|listing)\b"
)


@lru_cache
def _synonyms() -> dict[str, list[str]]:
    return json.loads(Path(__file__).parents[1].joinpath("categories.json").read_text(encoding="utf-8"))


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if word.endswith("s") and not word.endswith((*_NOT_PLURAL, "ss", "us", "is")):
        return word[:-1]
    return word


def _plural(word: str) -> str:
    if word.endswith("y") and word[-2:-1] not in "aeiou":
        return word[:-1] + "ies"
    if word.endswith(("ch", "sh", "x", "ss")):
        return word + "es"
    return word if word.endswith("s") else word + "s"


def terms(what: str) -> list[str]:
    """The ways a website may write the kind of organisation asked for."""
    head, _, last = verify.words(what).rpartition(" ")
    one = f"{head} {_singular(last)}".strip()
    many = f"{head} {_plural(_singular(last))}".strip()
    known = _synonyms().get(one) or _synonyms().get(one.removesuffix(" firm") + " company") or []
    return list(dict.fromkeys([one, many, *known]))


def queries(brief: SearchBrief, city: str) -> list[str]:
    where = f"{brief.area} {city}" if brief.area else city
    return [f"{brief.what} {where} official website", f"{brief.what} in {where} India", f"{brief.what} {where} contact"]


def _places() -> set[str]:
    return {verify.words(n) for names in cities.load().values() for n in names}


def _generic(kinds: list[str]) -> set[str]:
    words = set(verify.GENERIC_NAME_WORDS) | _FILLER_WORDS | _places()
    return words | {w for k in kinds for w in verify.words(k).split()}


def _is_slogan(name: str, kinds: list[str]) -> bool:
    """ "Best Hospital in Chennai" and "Hotels in Chennai" advertise; they are not names."""
    text = f" {verify.words(name)} "
    if any(f" {w} " in text for w in ("best", "top", "book", "leading", "no 1")):
        return True
    return any(f" {verify.words(k)} in {place} " in text for k in kinds for place in _places())


def _owns(name: str, tokens: list[str], domain: str, generic: set[str]) -> bool:
    """True if the web address is this organisation's. The words for its kind do not count:
    "hospital" in the address says nothing about which hospital."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    distinctive = [t for t in tokens if t not in generic and len(t) >= 2]
    if any((t in label) if len(t) >= 4 else len(t) == 3 and label.startswith(t) for t in distinctive):
        return True
    if "".join(tokens) == label and len(label) >= 8 and len(tokens) >= 2:
        return True
    return bool(distinctive) and _belongs_to(name, domain) and not any(t in label for t in generic if len(t) >= 4)


def _candidates(site: Site) -> list[str]:
    """Where a name is usually written, most reliable first."""
    found = [page.site_name for page in site.pages]
    for page in site.pages:
        found.extend(re.split(r"\s*[|\u2013\u2014:]\s*|\s+-\s+|,\s*", page.title))
    found.extend(match[1] for page in site.pages for match in _NAME.finditer(page.text))
    # Headings: short lines that are not sentences.
    found.extend(
        line for page in site.pages for line in page.text.split("\n") if not line.rstrip().endswith((".", "?", "!"))
    )
    return found


# An email, a path, a web address or a page heading is not the name of an organisation.
_NOT_A_NAME = re.compile(
    r"(?i)@|/|\.(?:com|in|org|net)\b|\b20\d\d\b|\b(?:list|form|calendar|submission|empanelled|helpdesk|login|website|welcome)\b"
)


def _name(site: Site, kinds: list[str]) -> tuple[str, Page] | None:
    """The organisation's name: written on the site, and recognisably the owner of this web address."""
    generic = _generic(kinds)
    for candidate in _candidates(site):
        name = _clean(" ".join(candidate.split())).strip(" .,|-")
        tokens = [t for t in verify.words(name).split() if t not in _LEGAL_ENDINGS]
        if not 1 <= len(tokens) <= 8 or len(name) > 120 or _is_slogan(name, kinds) or _NOT_A_NAME.search(name):
            continue
        if not _owns(name, tokens, site.domain, generic):
            continue
        page = next((p for p in site.pages if verify._contains(p.text, " ".join(tokens))), None)
        if page:
            return name[:255], page
    return None


def _named_as(name: str, kinds: list[str]) -> bool:
    """ "Apollo Hospitals", "Hotel Savera", "College of Engineering" say what they are. "Hospital Furniture" does not."""
    tokens = [t for t in verify.words(name).split() if t not in _LEGAL_ENDINGS]
    places = {verify.words(n) for names in cities.load().values() for n in names}
    while len(tokens) > 1 and tokens[-1] in places:
        tokens.pop()
    text = " ".join(tokens)
    name_words = verify.words(name)
    return any(
        text == k
        or text.endswith(" " + k)
        or f" {k} of " in f" {text} "
        or (" " in k and f" {k} " in f" {text} ")  # "Hindustan Institute of Technology and Science"
        or (" " in k and f" {k} " in f" {name_words} ")
        or (k == "hotel" and text.startswith("hotel "))
        for k in map(verify.words, kinds)
    )


def _says_it_is(site: Site, name: str, kinds: list[str]) -> tuple[str, str] | None:
    """(sentence, page) in which the organisation says it is this kind, not that it serves this kind."""
    pattern = re.compile(r"(?i)\b(?:" + "|".join(re.escape(k) for k in sorted(kinds, key=len, reverse=True)) + r")\b")
    subject = next(iter(verify.words(name).split()), "")
    for page in site.pages:
        for sentence in _sentences(Site(site.domain, (page,))):
            cue = _WE.search(sentence)
            if not cue and subject in verify.words(sentence).split():
                cue = _IS.search(sentence)
            if not cue:
                continue
            rest = sentence[cue.end() :]
            found = pattern.search(rest)
            if not found or _NEGATED.search(sentence) or _ABOUT_OTHERS.search(rest[: found.start()]):
                continue
            return sentence[:300], page.url
    return None


def _address(site: Site, city: str) -> tuple[str | None, str | None]:
    """A line of the website that is a postal address in the city: the city with one of its PIN codes."""
    for page in site.pages:
        for line in page.text.split("\n"):
            line = " ".join(line.split())
            if len(line) <= 300 and cities.address_in(line, city):
                return line, page.url
    return None, None


def is_listing_site(site: Site) -> bool:
    """A directory or marketplace listing other organisations, not an organisation's own website."""
    label = re.sub(r"[^a-z0-9]", "", site.domain.split(".")[0])
    if any(word in label for word in ("directory", "listings", "yellowpages")):
        return True
    own = re.compile(rf"(?i)\b(?:we are|{re.escape(label)} is) (?:a|an|the) (?:[\w-]+ ){{0,4}}(?:marketplace|directory|aggregator)\b")
    text = "\n".join(f"{page.title}\n{page.text}" for page in site.pages)
    return bool(_DIRECTORY.search(text) or own.search(text) or any(_LISTING.search(s) for s in _sentences(site)))


def check(site: Site, brief: SearchBrief, city: str | None) -> verify.Company | None:
    """The verifiable facts about the organisation behind `site`, or None if it is not one to save."""
    text = verify.words(" ".join(p.text for p in site.pages))
    if len(text) < 200 or any(verify.words(p) in text for p in verify.PARKED_PHRASES):
        return None
    kinds = terms(brief.what)
    mentioned = next((k for k in kinds if verify._contains(text, k)), None)
    if not mentioned or not verify._is_indian(site):
        return None
    if brief.area and not any(verify._contains(p.text, brief.area) for p in site.pages):
        return None
    if is_listing_site(site):
        return None
    named = _name(site, kinds)
    if not named:
        return None
    name, name_page = named
    said = _says_it_is(site, name, kinds)
    if any(verify._contains(f"{name} {said[0] if said else ''}", w) for w in brief.exclude):
        return None

    city_page, city_written = None, None
    if city:
        for page in site.pages:
            if written := cities.address_in(page.text, city):
                city_page, city_written = page, written
                break

    address, address_source = _address(site, city) if city else (None, None)
    if said:
        verified, quote, source = True, said[0], said[1]
    elif _named_as(name, kinds):
        verified, quote, source = True, name, name_page.url
    else:
        verified, quote = False, mentioned
        source = next(p.url for p in site.pages if verify._contains(p.text, mentioned))

    found = contacts.collect(site)
    return verify.Company(
        name=name,
        name_source=name_page.url,
        website=site.pages[0].url,
        city_source=city_page.url if city_page else None,
        city_as_written=city_written,
        business_type=brief.what,
        type_verified=verified,
        type_evidence=quote,
        type_source=source,
        address=address,
        address_source=address_source,
        emails=[(h.value, h.source_url) for h in found[0]],
        phones=[(h.value, h.source_url) for h in found[1]],
        email_hits=tuple(found[0]),
        phone_hits=tuple(found[1]),
        location_required=city is not None,
        searched_for=brief.what,
    )
