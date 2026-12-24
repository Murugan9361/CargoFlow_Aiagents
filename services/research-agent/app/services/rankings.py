""" "Top", "best", "largest", "leading": only a published ranking can say so.

A ranking is accepted from a government or public body (by its web address), an accreditation body or regulator
(it says so in its own name), or a recognised ranking publisher (app/sources.json, extendable from the
environment). The page is fetched in this run, its numbered entries are read by code, and the ranking is shown with
its link, the date the page gives for itself and the time it was fetched. Nothing is ranked by this service: when
no such page is found, the result says so and states the criteria that were used instead.
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from cargoflow_shared.adapters import AdapterError

from app import geo, sources
from app.adapters.web.fetch import FetchError, Page, domain_of
from app.adapters.web.sources import Candidate
from app.brief import SearchBrief
from app.services import general, listings, pipeline

log = logging.getLogger(__name__)

MIN_ENTRIES = 5  # fewer numbered entries than this is a paragraph with numbers, not a ranking
NO_RANKING = ("No published ranking from a government body, an accreditation body or a recognised ranking publisher "
              "was found on a page I could read.")
CRITERIA = ("These are organisations of the kind you asked for, each confirmed on its own website, in the order the "
            "web search returned them. They are not ranked, and no order of merit is implied.")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def queries(brief: SearchBrief, place: str | None, year: int) -> list[str]:
    where = general.where_words(brief, place) if not brief.world else "world"
    word = {"top": "top", "best": "best", "largest": "largest", "leading": "top"}[brief.ranking or "top"]
    found = [f"{brief.what} ranking {where} {year}", f"{word} {brief.what} {where} official ranking",
             f"{brief.what} {where} ranking list"]
    found += [f"{term} ranking {where}" for term in brief.local_terms[:1]]
    return list(dict.fromkeys(" ".join(q.split()) for q in found))


def _authority_first(urls: list[str]) -> list[str]:
    def order(url: str) -> int:
        domain = (urlsplit(url).hostname or "").removeprefix("www.")
        return 0 if sources.ranking_authority(domain) else 1

    return sorted(dict.fromkeys(urls), key=order)


def published(page: Page) -> str:
    """The date a ranking gives for itself: its own metadata, else a year in its title. Never the fetch time."""
    if page.published:
        return page.published[:10]
    years = _YEAR.findall(page.title)
    return years[-1] if years else "not stated"


async def find(search: Any, fetcher: Any, brief: SearchBrief, place: str | None, spend: Any, pages: int,
               searches: int = 2) -> dict[str, Any]:
    """{"status": "found", source, date, entries} or {"status": "none", looked_at, criteria}. Never raises."""
    looked_at: list[dict[str, str]] = []
    urls: list[str] = []
    for query in queries(brief, place, datetime.now(UTC).year)[:searches]:
        try:
            spend("searxng", "search")
            urls += await search.search(query, 0)
        except (AdapterError, pipeline.BudgetExceeded) as exc:
            looked_at.append({"url": "", "reason": f"search failed: {str(exc)[:120]}"})
    opened = 0
    for url in _authority_first(urls):
        domain = domain_of(url) or ""
        if sources.never_fetch(domain):
            continue
        # A page is opened only if its address already shows an accepted kind of source, or, for the first few
        # others, to read the name of the body behind it from the page itself.
        known = sources.ranking_authority(domain)
        if opened >= pages or (known is None and (sources.listed_secondary(domain) or opened >= max(2, pages // 2))):
            if known is None:
                looked_at.append({"url": url, "reason": "not a government, accreditation or recognised ranking source"})
            continue
        opened += 1
        try:
            page = await fetcher.read_page(url)
        except (FetchError, AttributeError) as exc:
            looked_at.append({"url": url, "reason": f"could not be read ({str(exc)[:80]})"})
            continue
        authority = sources.ranking_authority(domain_of(page.url) or domain, page.site_name or page.title)
        if authority is None:
            looked_at.append({"url": page.url, "reason": "not a government, accreditation or recognised ranking source"})
            continue
        entries = listings.ranked(page)
        if len(entries) < MIN_ENTRIES:
            looked_at.append({"url": page.url, "reason": "it shows no numbered ranking that could be read"})
            continue
        region = brief.country or geo.suffix_country(domain)
        named = {c.rank: c for c in listings.candidates(page, brief, region, source_type=authority, ranked_only=True) if c.rank}
        return {
            "status": "found", "source_url": page.url, "source_type": authority, "title": " ".join(page.title.split())[:200],
            "published": published(page), "fetched_at": page.fetched_at, "word": brief.ranking,
            "entries": [{"rank": n, "name": listings.name_of(text), "snippet": " ".join(text.split())[:240], "url": named[n].url if n in named else None}
                        for n, text, _ in entries if n in named],
            "candidates": [named[n] for n, _, _ in entries if n in named],
        }
    return {"status": "none", "note": NO_RANKING, "criteria": CRITERIA, "looked_at": looked_at[:12], "word": brief.ranking}


def stored(found: dict[str, Any]) -> dict[str, Any]:
    """What the run keeps of a ranking: everything but the candidate objects."""
    return {k: v for k, v in found.items() if k != "candidates"}


def candidates(found: dict[str, Any]) -> list[Candidate]:
    return list(found.get("candidates") or [])
