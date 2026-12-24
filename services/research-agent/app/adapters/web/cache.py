"""Remembers what was read from a website, by domain, so a repeat search does not fetch it again.

Only pages that were really fetched are stored, with the time they were fetched (the evidence keeps that
time). The cache holds public page text only, expires on its own (config), and is keyed by domain.
"""

import json
from dataclasses import asdict
from typing import Any

from app.adapters.web.fetch import Page, Site, domain_of
from app.timing import timed


def site_to_json(site: Site) -> str:
    return json.dumps(asdict(site), ensure_ascii=False)


def site_from_json(raw: str | bytes) -> Site:
    data = json.loads(raw)
    pages = tuple(
        Page(
            url=p["url"], text=p["text"], emails=tuple(p["emails"]), phones=tuple(p["phones"]), title=p["title"],
            site_name=p["site_name"], finds=tuple(tuple(f) for f in p["finds"]), fetched_at=p.get("fetched_at", ""),
            links=tuple(tuple(x) for x in p.get("links", ())), lang=p.get("lang", ""), published=p.get("published", ""),
            entries=tuple(tuple(x) for x in p.get("entries", ())), declared=tuple(tuple(x) for x in p.get("declared", ())),
        )
        for p in data["pages"]
    )
    return Site(domain=data["domain"], pages=pages)


class CachedFetcher:
    """Wraps the real fetcher: a domain read within `days` days is served from Redis."""

    def __init__(self, inner: Any, redis: Any, prefix: str, days: float) -> None:
        self._inner, self._redis, self._prefix, self._seconds = inner, redis, prefix, int(days * 86400)
        self.hits = 0

    def _key(self, domain: str) -> str:
        return f"{self._prefix}:research-agent:site:{domain}"

    async def read_site(self, url: str) -> Site:
        domain = domain_of(url)
        if domain and self._seconds > 0 and self._redis is not None:
            if cached := await self._redis.get(self._key(domain)):
                with timed("site.cache_hit", domain=domain):
                    self.hits += 1
                    return site_from_json(cached)
        site = await self._inner.read_site(url)
        if self._seconds > 0 and self._redis is not None and site.pages:
            await self._redis.set(self._key(site.domain), site_to_json(site), ex=self._seconds)
        return site

    async def read_site_fresh(self, url: str) -> Site:
        """Straight from the website, never from the cache: the owner asked for today's details. The cache is then
        updated, so the next search sees the same pages."""
        site = await self._inner.read_site(url)
        if self._seconds > 0 and self._redis is not None and site.pages:
            await self._redis.set(self._key(site.domain), site_to_json(site), ex=self._seconds)
        return site

    async def read_page(self, url: str) -> Page:
        return await self._inner.read_page(url)

    @property
    def user_agent(self) -> str:
        return getattr(self._inner, "user_agent", "")
