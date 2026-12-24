"""Looks a place name up on the geocoding server the owner configures (GEOCODER_URL; empty = off, the default).

The server is asked `GET /search?q=<place>&format=jsonv2&addressdetails=1`, the place-search interface the common
open-source geocoders share. Used once for each search request, never for bulk lookups: to learn the country and
region of the place that was typed, to find the centre of "near X", and to notice that a name belongs to several
places. Every answer is cached, requests are spaced (GEOCODER_MIN_INTERVAL) and each carries this service's own
User-Agent. Whoever sets GEOCODER_URL accepts that server's terms: its rate limit, its attribution and its licence.
"""

import asyncio
import hashlib
import json
import time
from dataclasses import asdict, dataclass
from typing import Any

import httpx

_KINDS = ("city", "town", "village", "municipality", "county", "state_district", "state", "province", "region", "country")
_last_call = 0.0
_gate = asyncio.Lock()


class GeocoderError(Exception):
    pass


@dataclass(frozen=True)
class Place:
    name: str
    label: str  # as the geocoder writes it in full
    country: str | None  # two-letter code
    region: str | None
    locality: str | None  # the city or town it lies in, when it is a part of one
    lat: float
    lon: float
    importance: float
    kind: str


def _place(item: dict[str, Any]) -> Place | None:
    try:
        lat, lon = float(item["lat"]), float(item["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    address = item.get("address") or {}
    locality = next((address[k] for k in ("city", "town", "municipality", "village", "county") if address.get(k)), None)
    region = next((address[k] for k in ("state", "province", "region", "state_district") if address.get(k)), None)
    name = item.get("name") or str(item.get("display_name") or "").split(",")[0].strip()
    if not name:
        return None
    return Place(
        name=name, label=str(item.get("display_name") or name)[:200], country=(address.get("country_code") or "").upper() or None,
        region=region, locality=locality if locality and locality != name else None, lat=lat, lon=lon,
        importance=float(item.get("importance") or 0.0), kind=str(item.get("addresstype") or item.get("type") or ""),
    )


class Geocoder:
    def __init__(self, url: str, redis: Any, prefix: str, *, user_agent: str, min_interval: float = 1.1,
                 cache_days: float = 30.0, timeout: float = 6.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url, self.redis, self.prefix = url.rstrip("/"), redis, prefix
        self.user_agent, self.min_interval, self.cache_seconds = user_agent, min_interval, int(cache_days * 86400)
        self.timeout, self.transport = timeout, transport

    def _key(self, text: str, country: str | None, language: str | None) -> str:
        digest = hashlib.sha1(f"{text.casefold()}|{country or ''}|{language or ''}".encode()).hexdigest()
        return f"{self.prefix}:research-agent:geocode:{digest}"

    async def lookup(self, text: str, country: str | None = None, language: str | None = None, limit: int = 5) -> list[Place]:
        """The places with this name, best first. An empty list when none is known. Raises GeocoderError when the
        geocoder cannot be reached, so the caller can say so and carry on with the place as it was typed."""
        global _last_call
        text = " ".join(text.split())[:120]
        if not text:
            return []
        key = self._key(text, country, language)
        if self.redis is not None:
            try:
                cached = await self.redis.get(key)
                if cached:
                    return [Place(**item) for item in json.loads(cached)]
            except Exception:
                pass
        params = {"q": text, "format": "jsonv2", "addressdetails": 1, "limit": limit, "accept-language": language or "en"}
        if country:
            params["countrycodes"] = country.lower()
        async with _gate:  # one request at a time, spaced, for the whole service
            wait = self.min_interval - (time.monotonic() - _last_call)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport,
                                             headers={"User-Agent": self.user_agent}) as client:
                    response = await client.get(f"{self.url}/search", params=params)
            except httpx.HTTPError as exc:
                raise GeocoderError(f"the place lookup did not answer ({type(exc).__name__})") from None
            finally:
                _last_call = time.monotonic()
        if response.status_code != 200:
            raise GeocoderError(f"the place lookup answered {response.status_code}")
        try:
            items = response.json()
        except ValueError:
            raise GeocoderError("the place lookup sent an answer that could not be read") from None
        places = [p for item in items if isinstance(item, dict) and (p := _place(item))]
        if self.redis is not None:
            try:
                await self.redis.set(key, json.dumps([asdict(p) for p in places]), ex=self.cache_seconds)
            except Exception:
                pass
        return places
