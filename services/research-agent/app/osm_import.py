"""Loads an `osmium export -f geojsonseq --add-unique-id=type_id` stream into the local map tables.

    osmium export filtered.osm.pbf ... | python -m app.osm_import india 2026-12-18

Replaces whatever copy was imported before. With --keep, nothing is deleted: only places the copy does not
already hold are added, so a wider extract can go on top of a smaller one. Only the osm_ tables are touched.
"""

import json
import sys
from collections.abc import Iterable, Iterator
from datetime import date

from sqlalchemy import Engine, delete, func, insert, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import make_engine

from app import models as m

BATCH = 5000
KEYS = ("amenity", "tourism", "office", "shop", "healthcare", "craft", "industrial", "man_made", "leisure",
        "building", "landuse", "aeroway", "railway")  # fmt: skip
RANKS = {"city": 1, "town": 2, "suburb": 3, "quarter": 4, "neighbourhood": 4, "village": 5, "locality": 6}


def _first(tags: dict, *keys: str, length: int = 255) -> str | None:
    for key in keys:
        if value := " ".join(str(tags.get(key) or "").split(";")[0].split()):
            return value[:length]
    return None


def _ref(uid: str) -> str:
    """osmium's ids: n1, w1, and a<2*way> or a<2*relation+1> for areas."""
    kind, number = uid[0], int(uid[1:])
    if kind == "a":
        kind, number = ("r" if number % 2 else "w"), number // 2
    return f"{ {'n': 'node', 'w': 'way', 'r': 'relation'}[kind]}/{number}"


def _centre(geometry: dict) -> tuple[float, float]:
    lons: list[float] = []
    lats: list[float] = []

    def walk(value) -> None:
        if value and isinstance(value[0], int | float):
            lons.append(value[0])
            lats.append(value[1])
        else:
            for item in value:
                walk(item)

    walk(geometry["coordinates"])
    # The middle of the bounding box.
    return (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2


def parse(lines: Iterable[str]) -> Iterator[tuple[type, dict]]:
    seen: set[str] = set()
    for line in lines:
        line = line.strip("\x1e \n")
        if not line:
            continue
        feature = json.loads(line)
        tags = feature.get("properties") or {}
        name = _first(tags, "name:en", "name")
        if not name:
            continue
        ref = _ref(feature["id"])
        if ref in seen:
            continue
        seen.add(ref)
        lat, lon = _centre(feature["geometry"])
        if rank := RANKS.get(tags.get("place", "")):
            names = [tags.get(k) for k in ("name", "name:en", "alt_name", "old_name", "official_name")]
            for variant in {" ".join(v.casefold().split())[:128] for n in names if n for v in str(n).split(";")}:
                if variant:
                    yield m.OsmLocality, {"name": variant, "rank": rank, "lat": lat, "lon": lon}
        kinds = [f"{k}={tags[k]}".replace(";", ",") for k in KEYS if tags.get(k)]
        if not kinds:
            continue
        stored = ";"
        for kind in kinds:
            if len(stored) + len(kind) < 254:
                stored += kind + ";"
        street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
        address = _first(tags, "addr:full", length=500) or ", ".join(
            filter(None, (street, tags.get("addr:suburb"), tags.get("addr:city"), tags.get("addr:postcode")))
        )
        yield m.OsmPlace, {
            "ref": ref, "name": name, "lat": lat, "lon": lon, "tags": stored,
            "website": _first(tags, "website", "contact:website", "url"),
            "email": _first(tags, "email", "contact:email"),
            "phone": _first(tags, "phone", "contact:phone", "contact:mobile", length=64),
            "address": address[:500] or None,
        }  # fmt: skip


def _locality_key(row) -> tuple[str, float, float]:
    return row["name"], round(row["lat"], 4), round(row["lon"], 4)


def load(engine: Engine, lines: Iterable[str], region: str, day: date, keep: bool = False) -> int:
    """How many places were added."""
    with Session(engine) as session:
        refs: set[str] = set()
        localities: set[tuple[str, float, float]] = set()
        if keep:  # the existing copy stays in use while this one is added to it
            refs = set(session.scalars(select(m.OsmPlace.ref)))
            columns = select(m.OsmLocality.name, m.OsmLocality.lat, m.OsmLocality.lon)
            localities = {_locality_key(row) for row in session.execute(columns).mappings()}
        else:  # no copy is "ready" while loading
            for model in (m.OsmImport, m.OsmPlace, m.OsmLocality):
                session.execute(delete(model))
            session.commit()
        batches: dict[type, list[dict]] = {m.OsmPlace: [], m.OsmLocality: []}
        places = 0

        def flush(model: type) -> None:
            if batches[model]:
                session.execute(insert(model), batches[model])
                session.commit()
                batches[model] = []

        for model, row in parse(lines):
            if keep and (row["ref"] in refs if model is m.OsmPlace else _locality_key(row) in localities):
                continue
            batches[model].append(row)
            places += model is m.OsmPlace
            if len(batches[model]) >= BATCH:
                flush(model)
                if model is m.OsmPlace and places % 100_000 < BATCH:
                    print(f"{places} places", flush=True)
        flush(m.OsmPlace)
        flush(m.OsmLocality)
        if places:
            total = session.scalar(select(func.count()).select_from(m.OsmPlace)) or 0
            session.add(m.OsmImport(region=region, data_date=day, places=total))
            session.commit()
        return places


if __name__ == "__main__":
    engine = make_engine()
    keep = "--keep" in sys.argv[3:]
    count = load(engine, sys.stdin, sys.argv[1], date.fromisoformat(sys.argv[2]), keep)
    print(f"added {count} places")
    sys.exit(0 if count or keep else 1)
