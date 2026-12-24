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

from app import geo
from app.adapters import ProviderAccessError
from app.brief import SearchBrief

MAX_SEARCH_FAILURES_IN_A_ROW = 3

Spend = Callable[[str, str], None]  # (provider, operation), recorded before each request


@dataclass(frozen=True)
class Candidate:
    url: str | None
    name: str | None = None  # as a list, a ranking or a directory wrote it
    via: str | None = None  # the secondary page that named it
    via_fetched_at: str | None = None
    via_snippet: str | None = None  # the exact entry of that page
    via_type: str | None = None  # what kind of source that page is
    rank: int | None = None  # its number in a published ranking
    # Contacts written beside the name on that page: [{"kind", "value", "snippet"}]. Never accepted as they are.
    hints: tuple[tuple[str, str, str], ...] = ()


class DiscoverySource(Protocol):
    label: str

    def candidates(self, brief: SearchBrief, city: str | None, wanted: int) -> AsyncIterator[Candidate]: ...


class SearchSource:
    """Web search. The query variants are asked at the same time (up to `concurrency`), and each one's results
    are handed on the moment that query answers, so the first organisations appear after the fastest query."""

    label = "Web search"

    def __init__(self, search, queries: Iterable[tuple[str, int]], spend: Spend, max_searches: int, concurrency: int = 4) -> None:
        self._search, self._queries, self._spend, self._max = search, queries, spend, max_searches
        self._concurrency = max(1, concurrency)
        self.asked = 0  # how many result pages were asked for, so a later pass can carry on after them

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
            self.asked += 1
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
                for url in sorted(urls, key=lambda u: not geo.is_public_body((urlsplit(u).hostname or "").removeprefix("www."))):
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
