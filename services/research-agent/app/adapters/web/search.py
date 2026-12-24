"""Client for our own SearXNG container. Free, no API key.

Returns result URLs and nothing else, on purpose. Titles and snippets are not evidence that a
company exists. Everything CargoFlow saves is read from the company's own website afterwards.

Speed: queries may be asked at the same time. Every request has a short timeout and there is no long retry:
a request that fails is asked once more, with a different set of engines. An engine that fails or is blocked
repeatedly is skipped for a while (a circuit breaker), and the skip is reported as a "source" of the run.

A slow moment is not a block. After one timeout SearXNG pauses that engine for a few seconds and answers every
other query of the run with "Suspended: timeout". That is SearXNG repeating itself, not a new failure, so it is
never counted by the circuit breaker; and a query that met only slow or paused engines waits a moment (shorter
than a block lasts, longer than SearXNG's pause) and is asked once more.
"""
import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import ProviderAccessError, QuotaExhausted
from app.timing import timed

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10.0  # longer than SearXNG's own limit (infra/searxng/settings.yml), so SearXNG names the slow engine
RETRY_PAUSE = 2.5  # longer than SearXNG pauses a slow engine, shorter than anything that is a real block
CACHE_SECONDS = 7 * 24 * 3600


class SearchBusy(AdapterError):
    """Nothing answered, but only because every engine was slow or paused. Worth one more try in a moment."""


def _is_echo(reason: str) -> bool:
    """SearXNG repeating that it has paused an engine ("Suspended: timeout"). Not news about the engine."""
    return reason.strip().lower().startswith("suspended")


def _is_passing(reason: str) -> bool:
    """A slow or dropped connection: gone in seconds. CAPTCHA, access denied and too many requests are not."""
    cause = reason.split(":", 1)[-1].strip().lower()
    return "timeout" in cause or "connection error" in cause


@dataclass
class EngineState:
    failures: int = 0
    down_until: float = 0.0
    last_reason: str | None = None
    answered: int = 0  # results this engine gave in this process
    asked: int = 0


@dataclass
class SearchStats:
    """What the run can say about its search sources."""

    engines: dict[str, EngineState] = field(default_factory=dict)

    def view(self, now: float) -> list[dict[str, Any]]:
        out = []
        for name, e in sorted(self.engines.items()):
            state = "skipped" if e.down_until > now else ("answering" if e.answered else "no results")
            if e.failures and e.down_until <= now and not e.answered:
                state = "failing"
            out.append({"engine": name, "state": state, "reason": e.last_reason, "results": e.answered})
        return out


class SearXNGSearch:
    def __init__(
        self,
        base_url: str,
        client: httpx.AsyncClient | None = None,
        redis: Any = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        engines: tuple[str, ...] = (),
        failures_before_skip: int = 2,
        rest_seconds: float = 600.0,
        retry_pause: float = RETRY_PAUSE,
        cache_seconds: float = CACHE_SECONDS,
        clock=time.monotonic,
        stats: "SearchStats | None" = None,
    ) -> None:
        if not base_url:
            raise ProviderAccessError("SEARXNG_URL is not set")
        self._url = base_url.rstrip("/") + "/search"
        self._client = client or httpx.AsyncClient(timeout=timeout, trust_env=False)
        self._timeout, self._redis, self._clock = timeout, redis, clock
        self._engines = engines
        self._limit, self._rest, self._cache_seconds = failures_before_skip, rest_seconds, cache_seconds
        self._pause = retry_pause
        # Shared by every run of the service, so an engine that failed in one run is skipped in the next.
        self.stats = stats or SearchStats()
        for engine in engines:
            self.stats.engines.setdefault(engine, EngineState())

    # ---- the circuit breaker ------------------------------------------------------------------------

    def _usable(self) -> list[str]:
        now = self._clock()
        return [e for e in self._engines if self.stats.engines[e].down_until <= now]

    def _note(self, answered: dict[str, int], unresponsive: list[tuple[str, str]], asked: list[str]) -> None:
        now = self._clock()
        for name in asked:
            state = self.stats.engines.setdefault(name, EngineState())
            state.asked += 1
            if answered.get(name):
                state.failures, state.last_reason = 0, None
                state.answered += answered[name]
        for name, reason in unresponsive:
            state = self.stats.engines.setdefault(name, EngineState())
            if _is_echo(reason):
                state.last_reason = state.last_reason or reason
                continue
            state.failures += 1
            state.last_reason = reason
            if state.failures >= self._limit:
                state.down_until = now + self._rest
                log.warning("search engine %s skipped for %ds: %s", name, self._rest, reason)

    def sources(self) -> list[dict[str, Any]]:
        return self.stats.view(self._clock())

    # ---- asking -------------------------------------------------------------------------------------

    async def search(self, query: str, page: int) -> list[str]:
        key = "cargoflow:research-agent:searxng:" + hashlib.sha256(f"{page}:{query}".encode()).hexdigest()
        if self._redis is not None and (cached := await self._redis.get(key)):
            return json.loads(cached)
        urls = await self._ask(query, page)
        if self._redis is not None and urls:
            await self._redis.set(key, json.dumps(urls), ex=int(self._cache_seconds))
        return urls

    async def _ask(self, query: str, page: int) -> list[str]:
        """One request, and one more with other engines if it failed. No long waits in between."""
        usable = self._usable()
        first = usable or list(self._engines)
        try:
            return await self._request(query, page, first)
        except (RetryableAdapterError, AdapterError) as exc:
            if isinstance(exc, ProviderAccessError | QuotaExhausted):
                raise
            others = [e for e in self._engines if e not in first]
            retry = others or first
            log.info("search retried with %s after: %s", retry, exc)
            if isinstance(exc, SearchBusy) and self._pause > 0:
                await asyncio.sleep(self._pause)
            return await self._request(query, page, retry)

    async def _request(self, query: str, page: int, engines: list[str]) -> list[str]:
        with timed("searxng.query", query=query, page=page + 1, engines=",".join(engines)) as t:
            return await self._timed_ask(query, page, engines, t)

    async def _timed_ask(self, query: str, page: int, engines: list[str], t: "timed") -> list[str]:
        params: dict[str, Any] = {"q": query, "format": "json", "pageno": page + 1}
        if engines:
            params["engines"] = ",".join(engines)
        try:
            response = await self._client.get(self._url, params=params, timeout=self._timeout)
        except httpx.ConnectError:
            raise ProviderAccessError("SearXNG is not reachable. Check that the searxng container is running.") from None
        except httpx.TimeoutException:
            raise RetryableAdapterError(f"SearXNG did not answer within {self._timeout:g} s") from None
        except httpx.TransportError as exc:
            raise RetryableAdapterError(f"SearXNG request failed: {type(exc).__name__}") from None
        status = response.status_code
        if status == 403:
            raise ProviderAccessError("SearXNG refused the request. JSON output must be enabled in infra/searxng/settings.yml.")
        if status == 429:
            raise QuotaExhausted("SearXNG says there have been too many searches. Try again later.")
        if status >= 500:
            raise RetryableAdapterError(f"SearXNG returned {status}")
        if status >= 400:
            raise AdapterError(f"SearXNG returned {status}")
        try:
            data = response.json()
            urls = [r["url"] for r in data["results"] if isinstance(r, dict) and isinstance(r.get("url"), str)]
            unresponsive = [
                (str(e[0]), " ".join(str(part) for part in e[1:])) if isinstance(e, list) and e else (str(e), "")
                for e in data.get("unresponsive_engines") or []
            ]
        except (ValueError, KeyError, AttributeError, TypeError):
            raise AdapterError("SearXNG returned an unexpected response") from None
        t.n = len(urls)
        answered: dict[str, int] = {}
        for r in data["results"]:
            for engine in r.get("engines") or []:
                answered[engine] = answered.get(engine, 0) + 1
        self._note(answered, unresponsive, engines)
        log.info("timing step=searxng.engines answered=%s unresponsive=%s", answered, unresponsive)
        if not urls and unresponsive:
            blocked = [f"{name} {reason}".strip() for name, reason in unresponsive]
            error = SearchBusy if all(_is_passing(reason) for _, reason in unresponsive) else AdapterError
            raise error("no search engine answered (" + "; ".join(blocked)[:300] + "). They may be rate-limiting us; try again later")
        return urls

    async def aclose(self) -> None:
        await self._client.aclose()
