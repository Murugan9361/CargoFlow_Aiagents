"""Our own copy of OpenStreetMap: what the importer keeps and what a search finds, all on the machine."""

import json
from datetime import date

import pytest
from web_helpers import no_network  # noqa: F401

from cargoflow_shared.adapters import AdapterError

from app import models as m
from app.adapters.web.localmap import LocalMap
from app.osm_import import load

CHENNAI = (13.0827, 80.2707)
ADYAR = (13.0012, 80.2565)


def feature(uid: str, at: tuple[float, float], **tags: str) -> str:
    point = {"type": "Point", "coordinates": [at[1], at[0]]}
    return "\x1e" + json.dumps({"type": "Feature", "id": uid, "geometry": point, "properties": tags}) + "\n"


def near(metres: int) -> tuple[float, float]:
    return ADYAR[0] + metres / 111_000, ADYAR[1]


LINES = [
    feature("n1", CHENNAI, place="city", name="Chennai"),
    feature("n2", ADYAR, place="suburb", name="Adyar"),
    feature("n3", (25.0, 85.0), place="village", name="Adyar"),  # another state's Adyar
    feature("n10", near(100), amenity="college", name="Sample Arts College"),
    feature("a22", near(150), amenity="college", name="Sample Arts College"),  # the same campus, as an outline
    feature("n12", near(900), amenity="university", name="Sample University", website="https://sample.ac.in"),
    feature("n13", near(5000), amenity="college", name="Sample Far College"),
    feature("n14", near(200), office="company", name="Sample Cargo Movers"),
    feature("n15", near(300), office="logistics", name="Sample Express", phone="+91 44 1234 5678"),
    feature("n16", near(100), highway="bus_stop", name="Cargo Gate"),
    feature("n17", near(400), man_made="works", name="Sample Steel"),
    feature("n18", near(500), landuse="industrial", name="Sample Industries"),
    feature("n19", near(500), amenity="hospital"),  # no name
]


@pytest.fixture
def local(engine) -> LocalMap:
    assert load(engine, LINES, "india", date(2026, 12, 18)) == 8
    return LocalMap(engine)


def no_requests(_: str) -> None:
    raise AssertionError("the local copy must not spend a public request")


async def find(local: LocalMap, what: str, area: str | None = "Adyar", radius: float | None = None) -> list:
    return await local.places([what], "Chennai", area, radius, 10, no_requests)


async def test_tagged_places_within_the_radius(local) -> None:
    assert local.label == "OpenStreetMap (local copy)"
    found = await find(local, "college")
    assert [p.name for p in found] == ["Sample University", "Sample Arts College"]  # with a website first
    assert found[0].url == "https://www.openstreetmap.org/node/12" and found[0].tag == "amenity=university"
    assert len(await find(local, "college", radius=6)) == 3


async def test_a_name_counts_only_on_a_business_and_says_so(local) -> None:
    found = await find(local, "logistics company")
    assert [p.name for p in found] == ["Sample Express", "Sample Cargo Movers"]  # tagged before named
    assert "matched by" in found[1].tag
    assert [p.name for p in await find(local, "manufacturing company")] == ["Sample Steel", "Sample Industries"]


async def test_a_city_search_and_unknown_places(local) -> None:
    assert len(await find(local, "university", area=None, radius=25)) == 1
    with pytest.raises(AdapterError, match="does not know the place"):
        await local.places(["college"], "Atlantis", None, None, 10, no_requests)


async def test_importing_again_replaces_the_copy(engine, session, local) -> None:
    assert load(engine, LINES[:4], "india", date(2027, 1, 1)) == 1
    assert session.query(m.OsmPlace).count() == 1 and session.query(m.OsmImport).count() == 1


def test_a_wider_extract_can_be_added_without_deleting(engine, session, local) -> None:
    wider = [*LINES, feature("n99", (19.07, 72.87), amenity="college", name="Sample Mumbai College")]
    assert load(engine, wider, "india", date(2026, 12, 18), keep=True) == 1
    assert session.query(m.OsmPlace).count() == 9 and session.query(m.OsmLocality).count() == 3
    assert session.query(m.OsmImport).order_by(m.OsmImport.id.desc()).first().places == 9


async def test_without_a_copy_the_online_map_is_used(engine) -> None:
    class Online:
        async def places(self, *args):
            return ["from the internet"]

    local = LocalMap(engine, Online())
    assert local.label == "OpenStreetMap" and await find(local, "college") == ["from the internet"]
