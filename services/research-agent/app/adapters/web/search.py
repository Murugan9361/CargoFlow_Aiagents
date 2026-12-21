"""Client for our own SearXNG container. Free, no API key.

Returns result URLs and nothing else, on purpose. Titles and snippets are not evidence that a
company exists. Everything CargoFlow saves is read from the company's own website afterwards.
"""
import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import ProviderAccessError, QuotaExhausted

# SearXNG asks public search engines on our behalf. Searching slowly makes them less likely to block us.
SECONDS_BETWEEN_SEARCHES = 6.0
CACHE_SECONDS = 6 * 3600


class SearXNGSearch:
    def __init__(
        self,
        base_url: str,
        client: httpx.AsyncClient | None = None,
        pause: float = SECONDS_BETWEEN_SEARCHES,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        redis: Any = None,
    ) -> None:
        if not base_url:
            raise ProviderAccessError("SEARXNG_URL is not set")
        self._url = base_url.rstrip("/") + "/search"
        self._client = client or httpx.AsyncClient(timeout=30.0, trust_env=False)
        self._pause, self._sleep, self._last = pause, sleep, None
        self._redis = redis

    async def search(self, query: str, page: int) -> list[str]:
        key = "cargoflow:research-agent:searxng:" + hashlib.sha256(f"{page}:{query}".encode()).hexdigest()
        if self._redis is not None and (cached := await self._redis.get(key)):
            return json.loads(cached)
        urls = await self._ask(query, page)
        if self._redis is not None and urls:
            await self._redis.set(key, json.dumps(urls), ex=CACHE_SECONDS)
        return urls

    async def _ask(self, query: str, page: int) -> list[str]:
        if self._last is not None:
            await self._sleep(max(0.0, self._last + self._pause - time.monotonic()))
        self._last = time.monotonic()
        try:
            response = await self._client.get(self._url, params={"q": query, "format": "json", "pageno": page + 1})
        except httpx.ConnectError:
            raise ProviderAccessError("SearXNG is not reachable. Check that the searxng container is running.") from None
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
            blocked = [" ".join(str(part) for part in e) if isinstance(e, list) else str(e)
                       for e in data.get("unresponsive_engines") or []]
        except (ValueError, KeyError, AttributeError, TypeError):
            raise AdapterError("SearXNG returned an unexpected response") from None
        if not urls and blocked:
            raise AdapterError("no search engine answered (" + "; ".join(blocked)[:300] + "). They may be rate-limiting us; try again later")
        return urls

    async def aclose(self) -> None:
        await self._client.aclose()
