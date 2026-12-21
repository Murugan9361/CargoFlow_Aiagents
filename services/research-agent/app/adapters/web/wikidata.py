"""Organisations from Wikidata: free, public domain (CC0), no key.

Edited by volunteers like OpenStreetMap, so what it says is "source-listed", never verified. An item is
near a place if it, or its headquarters, has coordinates there. Only kinds with a known class are asked.
"""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from cargoflow_shared.adapters import AdapterError

from app.adapters.web.osm import AREA_RADIUS_KM, CITY_RADIUS_KM, USER_AGENT, Place, _distance

URL = "https://query.wikidata.org/sparql"
CLASSES: dict[str, list[str]] = json.loads(
    Path(__file__).with_name("wikidata_classes.json").read_text(encoding="utf-8")
)
CACHE_SECONDS = 86400
Locate = Callable[[str | None, str, Callable[[str], None]], Awaitable[tuple[float, float]]]


def classes_for(terms: list[str]) -> list[str]:
    forms = list(terms)
    for term in terms:
        forms += [term.removesuffix(end) for end in (" company", " business", " firm")]
        for part in re.split(r",|\band\b", term):
            forms += [part.strip(), part.strip().removesuffix("s")]
    for form in forms:
        if form in CLASSES:
            return CLASSES[form]
    return []


def query_for(classes: list[str], lat: float, lon: float, radius_km: float, count: int) -> str:
    def around(subject: str) -> str:
        return (
            f"SERVICE wikibase:around {{ {subject} wdt:P625 ?coord . bd:serviceParam wikibase:center "
            f'"Point({lon:.5f} {lat:.5f})"^^geo:wktLiteral ; wikibase:radius "{radius_km:g}" . }}'
        )

    return f"""SELECT ?item ?itemLabel ?coord ?site ?email ?phone ?street WHERE {{
  hint:Query hint:optimizer "None" .
  VALUES ?class {{ {" ".join("wd:" + c for c in classes)} }}
  {{ {around("?item")} }} UNION {{ {around("?hq")} ?item wdt:P159 ?hq . }}
  ?item wdt:P31/wdt:P279* ?class .
  FILTER NOT EXISTS {{ ?item wdt:P576 ?dissolved }}
  FILTER NOT EXISTS {{ ?item wdt:P3999 ?closed }}
  OPTIONAL {{ ?item wdt:P856 ?site }} OPTIONAL {{ ?item wdt:P968 ?email }}
  OPTIONAL {{ ?item wdt:P1329 ?phone }} OPTIONAL {{ ?item wdt:P6375 ?street }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" . }}
}} LIMIT {count}"""


def _place(row: dict[str, Any], centre: tuple[float, float]) -> Place | None:
    def value(key: str) -> str | None:
        return " ".join(str(row.get(key, {}).get("value") or "").split()) or None

    qid = (value("item") or "").rsplit("/", 1)[-1]
    name = value("itemLabel")
    point = re.fullmatch(r"Point\((-?[\d.]+) (-?[\d.]+)\)", value("coord") or "")
    if not point or not name or name == qid:  # no English or usable name
        return None
    lon, lat = float(point[1]), float(point[2])
    email = (value("email") or "").removeprefix("mailto:") or None
    return Place(
        ref=f"wd:{qid}", name=name[:255], lat=lat, lon=lon, distance_km=round(_distance(centre, (lat, lon)), 2),
        tag="Wikidata class", website=value("site"), email=email, phone=value("phone"), address=value("street"),
    )  # fmt: skip


class WikidataPlaces:
    label = "Wikidata"

    def __init__(self, locate: Locate, redis: Any = None, client: httpx.AsyncClient | None = None) -> None:
        self._locate, self._redis = locate, redis
        self._client = client or httpx.AsyncClient(timeout=45.0, trust_env=False)

    async def _fetch(self, query: str, spend: Callable[[str], None]) -> Any:
        key = "cargoflow:research-agent:wikidata:" + hashlib.sha256(query.encode()).hexdigest()
        if self._redis is not None and (cached := await self._redis.get(key)):
            return json.loads(cached)
        problem = "did not answer"
        for _ in range(2):
            spend("query")
            try:
                response = await self._client.get(
                    URL, params={"query": query, "format": "json"}, headers={"User-Agent": USER_AGENT}
                )
                if response.status_code == 200:
                    data = response.json()["results"]["bindings"]
                    if self._redis is not None:
                        await self._redis.set(key, json.dumps(data), ex=CACHE_SECONDS)
                    return data
                problem = f"returned {response.status_code}"
                if response.status_code == 429:  # told to slow down: do not ask again now
                    break
            except httpx.TransportError as exc:
                problem = f"could not be reached ({type(exc).__name__})"
            except (ValueError, KeyError, TypeError):
                problem = "returned an unreadable answer"
        raise AdapterError(f"Wikidata {problem}")

    async def places(
        self, terms: list[str], city: str, area: str | None, radius_km: float | None, count: int,
        spend: Callable[[str], None],
    ) -> list[Place]:
        classes = classes_for(terms)
        if not classes:
            return []
        centre = await self._locate(area, city, spend)
        radius = radius_km or (AREA_RADIUS_KM if area else CITY_RADIUS_KM)
        rows = await self._fetch(query_for(classes, *centre, radius, count * 3), spend)
        found: dict[str, Place] = {}  # an item with several websites or coordinates comes back several times
        for row in rows:
            if place := _place(row, centre):
                found.setdefault(place.ref, place)
        ordered = sorted(found.values(), key=lambda p: (not p.website, not (p.phone or p.email), p.distance_km))
        return ordered[:count]

    async def aclose(self) -> None:
        await self._client.aclose()
