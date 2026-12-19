"""Organisations from OpenStreetMap: Nominatim finds the place, Overpass lists what is around it.

Both are free public services with no key and no guarantee. Requests are cached, spaced out,
counted against a daily limit and retried once. What OpenStreetMap says is a public listing written
by volunteers: it is stored as "listed", never as verified.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import Any

import httpx

from cargoflow_shared.adapters import AdapterError

log = logging.getLogger(__name__)

USER_AGENT = "CargoFlowResearch/0.1"
ATTRIBUTION = "© OpenStreetMap contributors"
CITY_RADIUS_KM = 10.0
AREA_RADIUS_KM = 2.0
SECONDS_BETWEEN = {"nominatim": 1.1, "overpass": 5.0}
CACHE_SECONDS = {"nominatim": 30 * 86400, "overpass": 86400}
RETRY_STATUSES = (429, 502, 503, 504)

# Words in the kind asked for (singular) to the OpenStreetMap tags that mean it. Data, so a new kind needs no code.
TAGS: dict[str, list[str]] = json.loads(Path(__file__).with_name("osm_tags.json").read_text(encoding="utf-8"))
NAME_KEYS = ("office", "shop", "amenity", "craft", "industrial", "tourism", "healthcare")


@dataclass(frozen=True)
class Place:
    ref: str  # "node/123"
    name: str
    lat: float
    lon: float
    distance_km: float
    tag: str  # "amenity=hospital": why it matched
    website: str | None
    email: str | None
    phone: str | None
    address: str | None

    @property
    def url(self) -> str:
        if self.ref.startswith("wd:"):
            return f"https://www.wikidata.org/wiki/{self.ref[3:]}"
        return f"https://www.openstreetmap.org/{self.ref}"

    @property
    def origin(self) -> str:
        return "wikidata" if self.ref.startswith("wd:") else "openstreetmap"

    @property
    def external_id(self) -> str:
        return self.ref if self.ref.startswith("wd:") else f"osm:{self.ref}"


def tags_for(terms: list[str]) -> list[tuple[str, str]]:
    """The tags for a kind, or for each part of "colleges and universities"."""
    # "3PL company" and "clinic business" mean what "3pl" and "clinic" mean.
    plain = [t.removesuffix(end) for end in (" company", " business", " firm") for t in terms if t.endswith(end)]
    for term in [*terms, *plain]:
        if term in TAGS:
            return [tuple(tag.split("=")) for tag in TAGS[term]]
    parts = [p.strip() for p in re.split(r",|\band\b", terms[0]) if p.strip()]
    found = [tag for p in parts for tag in TAGS.get(p, TAGS.get(p.removesuffix("s"), []))]
    return [tuple(tag.split("=")) for tag in dict.fromkeys(found)]


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


def query_for(terms: list[str], lat: float, lon: float, radius_km: float, count: int) -> str:
    around = f"(around:{int(radius_km * 1000)},{lat:.5f},{lon:.5f})"
    tags = tags_for(terms)
    if tags:
        parts = [f'nwr["{k}"="{v}"]["name"]{around};' for k, v in tags]
    else:  # an unmapped kind: an office or shop whose name says it
        word = re.sub(r"[^a-z0-9 ]", "", terms[0])
        parts = [f'nwr["name"~"{word}",i]["{k}"]{around};' for k in NAME_KEYS]
    return f"[out:json][timeout:25];({''.join(parts)});out center tags {count};"


def _first(tags: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        if value := " ".join(str(tags.get(key) or "").split(";")[0].split()):
            return value[:255]
    return None


def _place(element: dict[str, Any], centre: tuple[float, float]) -> Place | None:
    tags = element.get("tags") or {}
    point = element.get("center") or element
    name = _first(tags, "name:en", "name")
    if not name or "lat" not in point or "lon" not in point:
        return None
    street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
    address = _first(tags, "addr:full") or ", ".join(
        filter(None, (street, tags.get("addr:suburb"), tags.get("addr:city"), tags.get("addr:postcode")))
    )
    keys = ("amenity", "tourism", "office", "shop", "healthcare", "man_made", "industrial", "leisure", "craft", "building")
    return Place(
        ref=f"{element.get('type')}/{element.get('id')}",
        name=name,
        lat=point["lat"],
        lon=point["lon"],
        distance_km=round(_distance(centre, (point["lat"], point["lon"])), 2),
        tag=next((f"{k}={tags[k]}" for k in keys if k in tags), "name"),
        website=_first(tags, "website", "contact:website", "url"),
        email=_first(tags, "email", "contact:email"),
        phone=_first(tags, "phone", "contact:phone", "contact:mobile"),
        address=address[:500] or None,
    )


class OpenStreetMap:
    def __init__(
        self,
        nominatim_url: str,
        overpass_url: str,
        redis: Any = None,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        prefix: str = "cargoflow",
    ) -> None:
        # Several public Overpass servers may be listed, separated by commas: the next is tried if one fails.
        self._urls = {
            "nominatim": [nominatim_url.rstrip("/") + "/search"],
            "overpass": [u.strip() for u in overpass_url.split(",") if u.strip()],
        }
        self._client = client or httpx.AsyncClient(timeout=40.0, trust_env=False)
        self._redis, self._sleep, self._prefix = redis, sleep, prefix
        self._last: dict[str, float] = {}

    async def _fetch(self, service: str, params: dict[str, str], spend: Callable[[str], None]) -> Any:
        digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
        key = f"{self._prefix}:research-agent:osm:{service}:{digest}"
        if self._redis is not None and (cached := await self._redis.get(key)):
            return json.loads(cached)
        problem = "did not answer"
        urls = self._urls[service]
        attempts = max(2, len(urls))
        for attempt in range(attempts):
            if service in self._last:
                await self._sleep(max(0.0, self._last[service] + SECONDS_BETWEEN[service] - time.monotonic()))
            spend(service)
            self._last[service] = time.monotonic()
            try:
                headers = {"User-Agent": USER_AGENT}
                if service == "overpass":
                    response = await self._client.post(urls[attempt % len(urls)], data=params, headers=headers)
                else:
                    response = await self._client.get(urls[attempt % len(urls)], params=params, headers=headers)
            except httpx.TransportError as exc:
                problem = f"could not be reached ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError:  # a busy server may send an error page with 200: try the next
                        kind = response.headers.get("content-type", "no type").split(";")[0]
                        problem = f"returned an unreadable answer ({kind})"
                    else:
                        # Overpass reports a query it gave up on as a remark beside partial or no results.
                        remark = data.get("remark") if isinstance(data, dict) else None
                        if remark and "runtime error" in str(remark):
                            problem = f"gave up on the query ({str(remark)[:120]})"
                        else:
                            if self._redis is not None:
                                await self._redis.set(key, json.dumps(data), ex=CACHE_SECONDS[service])
                            return data
                else:
                    problem = f"returned {response.status_code}"
                    if response.status_code not in RETRY_STATUSES and len(urls) == 1:
                        break
            log.warning("%s server %s %s", service, httpx.URL(urls[attempt % len(urls)]).host, problem)
            if attempt < attempts - 1:
                await self._sleep(SECONDS_BETWEEN[service] * 2)
        raise AdapterError(f"{service} {problem}")

    async def locate(self, area: str | None, city: str, spend: Callable[[str], None]) -> tuple[float, float]:
        query = ", ".join(filter(None, (area, city, "India")))
        found = await self._fetch(
            "nominatim", {"q": query, "format": "jsonv2", "limit": "1", "countrycodes": "in"}, spend
        )
        try:
            return float(found[0]["lat"]), float(found[0]["lon"])
        except (IndexError, KeyError, TypeError, ValueError):
            raise AdapterError(f"nominatim does not know the place '{query}'") from None

    async def places(
        self,
        terms: list[str],
        city: str,
        area: str | None,
        radius_km: float | None,
        count: int,
        spend: Callable[[str], None],
    ) -> list[Place]:
        """Nearest first, those with a website or a contact before those with only a name."""
        lat, lon = await self.locate(area, city, spend)
        radius = radius_km or (AREA_RADIUS_KM if area else CITY_RADIUS_KM)
        data = await self._fetch("overpass", {"data": query_for(terms, lat, lon, radius, count)}, spend)
        try:
            found = [p for e in data["elements"] if (p := _place(e, (lat, lon)))]
        except (KeyError, TypeError):
            raise AdapterError("overpass returned an unexpected answer") from None
        return sorted(found, key=lambda p: (not p.website, not (p.phone or p.email), p.distance_km))

    async def aclose(self) -> None:
        await self._client.aclose()
