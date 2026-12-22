"""Where organisations are discovered. One adapter per source, all used the same way.

A source yields candidates. What happens to a candidate (reading its website, checking it, spotting a
duplicate, saving it) is the same for every source and every kind of organisation, in web_pipeline.
A source that fails is reported and the next one is tried.
"""

import asyncio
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
    """Web search. The query variants are asked at the same time (up to `concurrency`), and each one's results
    are handed on the moment that query answers, so the first organisations appear after the fastest query."""

    label = "Web search"

    def __init__(self, search, queries: Iterable[tuple[str, int]], spend: Spend, max_searches: int, concurrency: int = 4) -> None:
        self._search, self._queries, self._spend, self._max = search, queries, spend, max_searches
        self._concurrency = max(1, concurrency)

    async def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]:
        gate = asyncio.Semaphore(self._concurrency)

        async def ask(query: str, page: int) -> list[str]:
            async with gate:
                return await self._search.search(query, page)

        tasks: list[asyncio.Task[list[str]]] = []
        refused: Exception | None = None
        for number, (query, page) in enumerate(self._queries):
            if number >= self._max:
                break
            try:
                self._spend("searxng", "search")  # recorded before the request, as always
            except AdapterError as exc:  # the run's or the day's limit: keep what was already asked
                refused = exc
                break
            tasks.append(asyncio.create_task(ask(query, page)))
        failures, answered = 0, 0
        try:
            for done in asyncio.as_completed(tasks):
                try:
                    urls = await done
                except ProviderAccessError:
                    raise
                except AdapterError as exc:
                    failures += 1
                    last = exc
                    continue
                answered += 1
                # Government and recognised institution addresses first; otherwise the search order.
                for url in sorted(urls, key=lambda u: not (urlsplit(u).hostname or "").endswith(OFFICIAL_SUFFIXES)):
                    yield Candidate(url)
            if not answered and failures:
                raise AdapterError(f"Web search is not working: {last}") from None
            if refused is not None:
                raise refused
        finally:
            for task in tasks:
                task.cancel()


class GivenWebsites:
    """The owner's own list: nothing is searched for."""

    label = "Your websites"

    async def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]:
        for url in brief.websites:
            yield Candidate(url)
