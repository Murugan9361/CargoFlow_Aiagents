"""Organisations from our own copy of OpenStreetMap, imported into MySQL by app.osm_import.

No request leaves the machine for a search. The online services are only used when no copy has been
imported, or to find a place name the copy does not know. Data: OpenStreetMap contributors, ODbL.
"""

import json
import re
from collections.abc import Callable
from datetime import date
from math import cos, radians
from pathlib import Path

from sqlalchemy import Engine, and_, or_, select
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError

from app import models as m
from app.adapters.web.osm import AREA_RADIUS_KM, CITY_RADIUS_KM, TAGS, OpenStreetMap, Place, _distance, tags_for

NAMES: dict[str, list[str]] = json.loads(Path(__file__).with_name("osm_names.json").read_text(encoding="utf-8"))
# A name alone only counts on something that is a business or a building, not a bus stop or a street.
BUSINESS_KEYS = ("office", "shop", "craft", "industrial", "man_made", "building", "landuse")
ALIASES = {"bangalore": "bengaluru", "bombay": "mumbai", "madras": "chennai", "calcutta": "kolkata",
           "trichy": "tiruchirappalli", "tuticorin": "thoothukudi", "cochin": "kochi", "mysore": "mysuru",
           "pondicherry": "puducherry", "gurgaon": "gurugram", "mangalore": "mangaluru"}  # fmt: skip
NEAR_CITY_DEGREES = 0.45  # about 50 km: how far from its city a named area may be
MAX_ROWS = 20_000


def _forms(terms: list[str]) -> list[str]:
    plain = [t.removesuffix(end) for end in (" company", " business", " firm") for t in terms if t.endswith(end)]
    parts = [p.strip() for p in re.split(r",|\band\b", terms[0]) if p.strip()]
    return [*terms, *plain, *parts, *(p.removesuffix("s") for p in parts)]


def name_words(terms: list[str]) -> list[str]:
    """Words that in a name mean this kind. For a kind with no tags, the kind itself."""
    for term in _forms(terms):
        if term in NAMES:
            return NAMES[term]
    if tags_for(terms) or any(t in TAGS for t in terms):
        return []
    word = re.sub(r"[^a-z0-9 ]", "", terms[0])
    return [word] if len(word) >= 3 else []


def _box(model, lat: float, lon: float, lat_degrees: float):
    lon_degrees = lat_degrees / max(cos(radians(lat)), 0.2)
    return and_(model.lat.between(lat - lat_degrees, lat + lat_degrees),
                model.lon.between(lon - lon_degrees, lon + lon_degrees))  # fmt: skip


def data_date(session: Session) -> date | None:
    """The date of the imported copy, or None if there is none."""
    return session.scalar(select(m.OsmImport.data_date).order_by(m.OsmImport.id.desc()).limit(1))


class LocalMap:
    def __init__(self, engine: Engine, online: OpenStreetMap | None = None) -> None:
        self._engine, self._online = engine, online
        with Session(engine) as session:
            self.ready = data_date(session) is not None
        self.label = "OpenStreetMap (local copy)" if self.ready else "OpenStreetMap"

    def _locality(self, session: Session, name: str, near: tuple[float, float] | None) -> tuple[float, float] | None:
        wanted = " ".join(name.casefold().split())
        names = {wanted, ALIASES.get(wanted, wanted)}
        stmt = select(m.OsmLocality.lat, m.OsmLocality.lon, m.OsmLocality.rank).where(m.OsmLocality.name.in_(names))
        if near:
            rows = session.execute(stmt.where(_box(m.OsmLocality, *near, NEAR_CITY_DEGREES))).all()
            if rows:
                best = min(rows, key=lambda r: _distance(near, (r.lat, r.lon)))
                return best.lat, best.lon
            # A landmark rather than a locality: a station, an airport, a named building.
            found = session.execute(
                select(m.OsmPlace.lat, m.OsmPlace.lon)
                .where(_box(m.OsmPlace, *near, NEAR_CITY_DEGREES), m.OsmPlace.name.istartswith(name, autoescape=True))
                .limit(1)
            ).first()
            return (found.lat, found.lon) if found else None
        best = session.execute(stmt.order_by(m.OsmLocality.rank).limit(1)).first()
        return (best.lat, best.lon) if best else None

    async def locate(self, area: str | None, city: str, spend: Callable[[str], None]) -> tuple[float, float]:
        with Session(self._engine) as session:
            centre = self._locality(session, city, None)
            if centre and area:
                centre = self._locality(session, area, centre)
        if centre:
            return centre
        if self._online is None:
            raise AdapterError(f"the local map does not know the place '{', '.join(filter(None, (area, city)))}'")
        return await self._online.locate(area, city, spend)

    async def places(
        self, terms: list[str], city: str, area: str | None, radius_km: float | None, count: int,
        spend: Callable[[str], None],
    ) -> list[Place]:
        """Tagged as the kind first, then matched by name; those with a website or contact first."""
        if not self.ready:
            if self._online is None:
                raise AdapterError("no map copy has been imported")
            return await self._online.places(terms, city, area, radius_km, count, spend)
        centre = await self.locate(area, city, spend)
        radius = radius_km or (AREA_RADIUS_KM if area else CITY_RADIUS_KM)
        tags = [f"{k}={v}" for k, v in tags_for(terms)]
        words = name_words(terms)
        wanted = [m.OsmPlace.tags.contains(f";{t};", autoescape=True) for t in tags]
        if words:
            named = or_(*(m.OsmPlace.name.icontains(w, autoescape=True) for w in words))
            business = or_(*(m.OsmPlace.tags.contains(f";{k}=") for k in BUSINESS_KEYS))
            wanted.append(and_(named, business))
        if not wanted:
            return []
        with Session(self._engine) as session:
            rows = session.scalars(
                select(m.OsmPlace).where(_box(m.OsmPlace, *centre, radius / 111.0), or_(*wanted)).limit(MAX_ROWS)
            ).all()
        found: list[tuple[bool, Place]] = []
        for row in rows:
            distance = _distance(centre, (row.lat, row.lon))
            if distance > radius:
                continue
            own = [t for t in row.tags.split(";") if t]
            match = next((t for t in tags if t in own), None)
            word = None if match else next((w for w in words if w in row.name.casefold()), "")
            found.append((match is None, Place(
                ref=row.ref, name=row.name, lat=row.lat, lon=row.lon, distance_km=round(distance, 2),
                tag=match or f'{own[0] if own else "name"}, matched by "{word.strip()}" in the name',
                website=row.website, email=row.email, phone=row.phone, address=row.address,
            )))  # fmt: skip
        found.sort(key=lambda f: (f[0], not f[1].website, not (f[1].phone or f[1].email), f[1].distance_km))
        # A campus or a shop is often mapped twice, as a point and as an outline.
        kept: list[Place] = []
        for _, place in found:
            if any(k.name.casefold() == place.name.casefold() and _distance((k.lat, k.lon), (place.lat, place.lon)) < 0.4
                   for k in kept):  # fmt: skip
                continue
            kept.append(place)
            if len(kept) >= count:
                break
        return kept

    async def aclose(self) -> None:
        if self._online is not None:
            await self._online.aclose()
