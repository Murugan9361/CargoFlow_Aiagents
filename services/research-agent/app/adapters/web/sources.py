"""Where organisations are discovered. One adapter per source, all used the same way.

A source yields candidates. What happens to a candidate (reading its website, checking it, spotting a
duplicate, saving it) is the same for every source and every kind of organisation, in web_pipeline.
A source that fails is reported and the next one is tried.
"""

from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from cargoflow_shared.adapters import AdapterError

from app.adapters import ProviderAccessError
from app.adapters.web.osm import OpenStreetMap, Place
from app.brief import SearchBrief
from app.services.verify import OFFICIAL_SUFFIXES

MAX_SEARCH_FAILURES_IN_A_ROW = 3

Spend = Callable[[str, str], None]  # (provider, operation), recorded before each request


@dataclass(frozen=True)
class Candidate:
    url: str | None
    place: Place | None = None  # set when a map listed it


class DiscoverySource(Protocol):
    label: str

    def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]: ...


class MapSource:
    label = "OpenStreetMap"

    def __init__(self, places: OpenStreetMap, terms: list[str], spend: Spend, provider: str = "osm") -> None:
        self._places, self._terms, self._spend = places, terms, spend
        self.label, self._provider = getattr(places, "label", self.label), provider

    async def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]:
        found = await self._places.places(
            self._terms, city, brief.area, brief.radius_km, min(wanted * 4, 200),
            lambda service: self._spend(self._provider, service),
        )  # fmt: skip
        for place in found:
            yield Candidate(place.website, place)


class SearchSource:
    label = "Web search"

    def __init__(self, search, queries: Iterable[tuple[str, int]], spend: Spend, max_searches: int) -> None:
        self._search, self._queries, self._spend, self._max = search, queries, spend, max_searches

    async def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]:
        failures = 0
        for number, (query, page) in enumerate(self._queries):
            if number >= self._max:
                return
            self._spend("searxng", "search")
            try:
                urls = await self._search.search(query, page)
            except ProviderAccessError:
                raise
            except AdapterError as exc:
                failures += 1
                if failures >= MAX_SEARCH_FAILURES_IN_A_ROW:
                    raise AdapterError(f"Web search is not working: {exc}") from None
                continue
            failures = 0
            # Government and recognised institution addresses first; otherwise the search order.
            for url in sorted(urls, key=lambda u: not (urlsplit(u).hostname or "").endswith(OFFICIAL_SUFFIXES)):
                yield Candidate(url)


class GivenWebsites:
    """The owner's own list: nothing is searched for."""

    label = "Your websites"

    async def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]:
        for url in brief.websites:
            yield Candidate(url)
