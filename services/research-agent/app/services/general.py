"""Verification for any kind of organisation, anywhere. Fixed rules, no AI, no cost.

Only what is written on the organisation's own website is saved as confirmed. An organisation is Enriched when
its name, that it is the kind asked for, the place (if one was asked for) and a contact detail are all confirmed.
With its name and only a mention of the kind, it is saved as "Needs review" for a person to decide.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from app import geo, request
from app.adapters.web.fetch import Page, Site
from app.adapters.web.rules import _ABOUT_OTHERS, _IS, _NAME, _NEGATED, _WE, _belongs_to, _clean, _sentences, ascii_forms
from app.brief import SearchBrief
from app.services import contacts, location, verify

_LEGAL_ENDINGS = verify._LEGAL_ENDINGS
# Words of a page heading or advertisement, which never identify one organisation.
_FILLER_WORDS = frozenset(
    {"in", "of", "at", "for", "to", "a", "an", "our", "your", "near", "me", "book", "now", "online"}
)
_LISTING = re.compile(r"\bwe (?:are|run|provide|offer)\b[^.]{0,60}\b(directory|marketplace|listing)\b", re.I)
# What a directory says of itself. A hospital's "doctor directory" or a seller on a marketplace is not one.
_DIRECTORY = re.compile(
    r"(?i)\b(?:business|company|companies|suppliers?|manufacturers?|b2b|trade|industry)[ -]directory\b"
    r"|\b(?:list|add|submit|claim) your (?:[\w-]+ ){0,2}(?:company|business|listing)\b"
)


@lru_cache
def _synonyms() -> dict[str, list[str]]:
    return json.loads(Path(__file__).parents[1].joinpath("categories.json").read_text(encoding="utf-8"))


_singular, _plural = request.singular, request.plural


def terms(what: str, local: list[str] | tuple[str, ...] = ()) -> list[str]:
    """The ways a website may write the kind of organisation asked for, in English and in the place's own language."""
    head, _, last = verify.words(what).rpartition(" ")
    one = f"{head} {_singular(last)}".strip()
    many = f"{head} {_plural(_singular(last))}".strip()
    known = _synonyms().get(one) or _synonyms().get(one.removesuffix(" firm") + " company") or []
    return list(dict.fromkeys([one, many, *known, *(verify.words(t) for t in local if verify.words(t))]))


def where_words(brief: SearchBrief, place: str | None, area: str | None = None) -> str:
    """The place as it is put in a search query: area, place, region and country, each once."""
    country = geo.country_name(brief.country)
    parts = [area or brief.area, place, brief.region if brief.region and brief.region != place else None,
             country if country and country != place else None]
    return " ".join(dict.fromkeys(p for p in parts if p))


def queries(brief: SearchBrief, place: str | None) -> list[str]:
    """The questions put to the search engine: in English, and in the place's own words for the kind when known."""
    kinds = [brief.what, *brief.local_terms[:2]]
    if brief.world or not (place or brief.area):
        found = [f"{brief.what} official website", f"list of {brief.what}", f"{brief.what} contact"]
        return list(dict.fromkeys(found + [f"{k} official website" for k in kinds[1:]]))
    found: list[str] = []
    areas = [brief.area, *brief.also_areas] if brief.area and brief.also_areas else [brief.area]
    for area in areas:
        where = where_words(brief, place, area)
        found += [f"{brief.what} {where} official website", f"{brief.what} in {where}"]
        found += [f"{k} {where}" for k in kinds[1:]]
        if len(areas) == 1:
            found += [f"{brief.what} {where} contact", f"list of {brief.what} in {where}"]
    return list(dict.fromkeys(found))


def place_words(brief: SearchBrief, place: str | None) -> set[str]:
    """Every word of the place that was searched: they are part of many names and identify nobody."""
    out: set[str] = set()
    for name in brief.places(place):
        out |= set(verify.words(name).split())
    return out


def _generic(kinds: list[str], places: set[str]) -> set[str]:
    words = set(verify.GENERIC_NAME_WORDS) | _FILLER_WORDS | places
    return words | {w for k in kinds for w in verify.words(k).split()}


def _is_slogan(name: str, kinds: list[str], places: list[str]) -> bool:
    """ "Best Hospital in Lisbon" and "Hotels in Lisbon" advertise; they are not names."""
    text = f" {verify.words(name)} "
    if any(f" {w} " in text for w in ("best", "top", "book", "leading", "no 1")):
        return True
    return any(f" {verify.words(k)} in {verify.words(place)} " in text for k in kinds for place in places)


def _owns(name: str, tokens: list[str], domain: str, generic: set[str], places: set[str]) -> bool:
    """True if the web address is this organisation's. The words for its kind do not count:
    "hospital" in the address says nothing about which hospital."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    distinctive = [t for t in tokens if t not in generic and len(t) >= 2]
    for token in distinctive:
        for form in ascii_forms(token):
            if (form in label) if len(form) >= 4 else len(form) == 3 and label.startswith(form):
                return True
    joined = "".join(sorted(ascii_forms(t))[0] for t in tokens if ascii_forms(t))
    if joined == label and len(label) >= 8 and len(tokens) >= 2:
        return True
    return bool(distinctive) and _belongs_to(name, domain, places) and not any(t in label for t in generic if len(t) >= 4)


def _declared_names(site: Site) -> list[str]:
    """The name the site gives itself in its own metadata: og:site_name, or the organisation in its schema.org data."""
    found = [page.site_name for page in site.pages[:1]]
    found += [value for page in site.pages[:1] for key, value in page.declared if key == "name"]
    return [n for n in dict.fromkeys(found) if n]


def _candidates(site: Site) -> list[str]:
    """Where a name is usually written, most reliable first."""
    found = [page.site_name for page in site.pages]
    found += [value for page in site.pages for key, value in page.declared if key == "name"]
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
    r"(?i)@|/|\w\.(?:com|org|net|edu|gov|info|biz|[a-z]{2})(?![\w.])|\b20\d\d\b|"
    r"\b(?:list|form|calendar|submission|empanelled|helpdesk|login|website|welcome)\b"
)


def _name(site: Site, kinds: list[str], brief: SearchBrief, place: str | None) -> tuple[str, Page] | None:
    """The organisation's name: written on the site, and recognisably the owner of this web address."""
    places = place_words(brief, place)
    generic = _generic(kinds, places)
    named = brief.places(place)
    for candidate in _candidates(site):
        name = _clean(" ".join(candidate.split())).strip(" .,|-")
        tokens = [t for t in verify.words(name).split() if t not in _LEGAL_ENDINGS]
        if not 1 <= len(tokens) <= 8 or len(name) > 120 or _is_slogan(name, kinds, named) or _NOT_A_NAME.search(name):
            continue
        if not _owns(name, tokens, site.domain, generic, places):
            continue
        page = next((p for p in site.pages if verify._contains(p.text, " ".join(tokens))), None)
        if page:
            return name[:255], page
    # A name in a script a web address cannot carry (Chinese, Arabic, Hindi...): the name the site declares for
    # itself in its own metadata is taken, as long as it is also written on the page.
    for candidate in _declared_names(site):
        name = " ".join(candidate.split()).strip(" .,|-")
        if not name.isascii() and 2 <= len(name) <= 120 and not _is_slogan(name, kinds, named) and "@" not in name:
            page = next((p for p in site.pages if name.casefold() in p.text.casefold() or name.casefold() in p.title.casefold()), None)
            if page:
                return name[:255], page
    return None


def _named_as(name: str, kinds: list[str], places: set[str]) -> bool:
    """ "Apollo Hospitals", "Hotel Savera", "College of Engineering" say what they are. "Hospital Furniture" does not."""
    tokens = [t for t in verify.words(name).split() if t not in _LEGAL_ENDINGS]
    while len(tokens) > 1 and tokens[-1] in places:
        tokens.pop()
    text = " ".join(tokens)
    name_words = verify.words(name)
    return any(
        text == k
        or text.endswith(" " + k)
        or f" {k} of " in f" {text} "
        or (" " in k and f" {k} " in f" {text} ")
        or (" " in k and f" {k} " in f" {name_words} ")
        or (k == "hotel" and text.startswith("hotel "))
        or (not k.isascii() and k in text)  # a kind written in the place's own language, wherever it stands in the name
        or (len(k) >= 6 and text.startswith(k + " "))  # "Universität Potsdam", "Hospital Italiano"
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
    return diagnose(site, brief, city)[0]


def diagnose(site: Site, brief: SearchBrief, city: str | None) -> tuple[verify.Company | None, str | None]:
    """(facts, None) for an organisation to save, or (None, the plain reason it is not one)."""
    raw = " ".join(p.text for p in site.pages)
    text = verify.words(raw)
    if len(text) < 200:
        return None, "its website has almost no text"
    if any(verify.words(p) in text for p in verify.PARKED_PHRASES):
        return None, "parked or placeholder website"
    kinds = terms(brief.what, brief.local_terms)
    mentioned = next((k for k in kinds if verify._contains(text, k)), None)
    if not mentioned:  # languages written without spaces between words
        mentioned = next((k for k in kinds if not k.isascii() and k in text), None)
    if not mentioned:
        return None, f"its website never mentions {brief.what}"
    areas = [a for a in (brief.area, *brief.also_areas) if a]
    where = location.locate(site, city, areas=areas, country=brief.country, region=brief.region, centre=brief.centre,
                            radius_km=brief.radius_km if brief.centre else None)
    near = where.method == "coordinates"
    if areas and not near and not any(location._has(p.text, a) for a in areas for p in site.pages):
        return None, f"its website does not mention {', '.join(areas)}" if len(areas) > 1 else f"its website does not mention {areas[0]}"
    if is_listing_site(site):
        return None, "a directory or listing site, not an organisation's own"
    named = _name(site, kinds, brief, city)
    if not named:
        return None, "no organisation name could be read from its website"
    name, name_page = named
    said = _says_it_is(site, name, kinds)
    if any(verify._contains(f"{name} {said[0] if said else ''}", w) for w in brief.exclude):
        return None, "matches a word you asked to leave out"

    places = place_words(brief, city)
    if said:
        verified, quote, source = True, said[0], said[1]
    elif _named_as(name, kinds, places):
        verified, quote, source = True, name, name_page.url
    else:
        verified, quote = False, mentioned
        source = next((p.url for p in site.pages if verify._contains(p.text, mentioned) or mentioned in verify.words(p.text)), site.pages[0].url)

    country = where.country or brief.country
    found = contacts.collect(site, country)
    fetched = {p.url: p.fetched_at for p in site.pages if p.fetched_at}
    by_url = {p.url: p for p in site.pages}
    type_page = by_url.get(source)
    company = verify.Company(
        name=name,
        name_source=name_page.url,
        website=site.pages[0].url,
        city_source=where.source_url if where.written else None,
        city_as_written=where.written,
        business_type=brief.what,
        type_verified=verified,
        type_evidence=quote,
        type_source=source,
        address=where.address,
        address_source=where.address_source,
        emails=[(h.value, h.source_url) for h in found[0]],
        phones=[(h.value, h.source_url) for h in found[1]],
        email_hits=tuple(found[0]),
        phone_hits=tuple(found[1]),
        location_required=bool(city or areas) and not brief.world,
        searched_for=brief.what,
        domain=site.domain,
        fetched=fetched,
        snippets={
            "company_name": verify.snippet_of(name_page.text, name) or name,
            "location": where.written,
            "address": where.address,
            "business_type": quote if verified else verify.snippet_of(type_page.text, mentioned) if type_page else mentioned,
        },
        methods={"location": where.method, "address": "structured data" if where.address and where.address != where.written else where.method},
        location_verified=where.verified,
        country=where.country,
        country_source=where.country_source,
        coordinates=where.coordinates,
    )
    return company, None
