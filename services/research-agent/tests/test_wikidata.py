"""Wikidata as a second source: what is kept, and how it combines with the map."""

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from test_web_pipeline import FakeSearch, FakeWeb
from web_helpers import no_network, web_settings  # noqa: F401

from cargoflow_shared.adapters import AdapterError

from app import models as m
from app.adapters.web.osm import Place
from app.adapters.web.wikidata import WikidataPlaces, classes_for, query_for
from app.brief import SearchBrief
from app.services import review, web_pipeline


def binding(qid: str, name: str, **more: str) -> dict:
    values = {"item": f"http://www.wikidata.org/entity/{qid}", "itemLabel": name, "coord": "Point(80.25 13.0)"}
    return {key: {"value": value} for key, value in (values | more).items()}


async def here(*_):
    return 13.0, 80.25


def source(handle) -> WikidataPlaces:
    return WikidataPlaces(here, client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))


def test_kinds_map_to_classes_and_unknown_kinds_ask_nothing() -> None:
    assert classes_for(["colleges and universities"]) == ["Q189004", "Q3918"]
    assert classes_for(["it company", "it companies"]) and classes_for(["florist"]) == []
    assert 'radius "2"' in query_for(["Q16917"], 13.0, 80.25, 2.0, 30)


async def test_places_are_read_once_each_with_their_source() -> None:
    answer = [
        binding("Q1", "Sample College", site="https://sample.ac.in", email="mailto:info@sample.ac.in"),
        binding("Q1", "Sample College", site="https://other.sample.ac.in"),
        binding("Q2", "Q2"),  # no usable name
    ]
    wikidata = source(lambda _: httpx.Response(200, json={"results": {"bindings": answer}}))
    (place,) = await wikidata.places(["college"], "Chennai", None, None, 10, lambda _: None)
    assert place.url == "https://www.wikidata.org/wiki/Q1" and place.external_id == "wd:Q1"
    assert (place.email, place.origin) == ("info@sample.ac.in", "wikidata")


async def test_a_refusal_is_reported_and_not_retried() -> None:
    calls: list = []
    wikidata = source(lambda request: calls.append(request) or httpx.Response(429))
    with pytest.raises(AdapterError, match="returned 429"):
        await wikidata.places(["college"], "Chennai", None, None, 10, lambda _: None)
    assert len(calls) == 1


def listed(ref: str, name: str) -> Place:
    return Place(ref, name, 13.0, 80.25, 0.1, "amenity=college", None, None, None, None)


class Listing:
    def __init__(self, label: str, *found: Place) -> None:
        self.label, self.found = label, list(found)

    async def places(self, *_):
        return self.found


async def test_two_sources_share_the_results_and_agreement_is_one_row(session, engine) -> None:
    run = m.ResearchRun(trigger="manual", status="running", adapter_mode="web")
    session.add(run)
    session.commit()
    await web_pipeline.execute_web_run(
        engine, run.id, web_settings(extractor="rules", osm_enabled=True, wikidata_enabled=True), "Chennai",
        FakeAsyncRedis(), FakeSearch([]), FakeWeb(), None,
        brief=SearchBrief(what="colleges", limit=10),
        places=Listing("OpenStreetMap", listed("node/1", "Sample College")),
        wikidata=Listing("Wikidata", listed("wd:Q1", "Sample College"), listed("wd:Q2", "Other College")),
    )  # fmt: skip
    found = {company.name: company for company in session.query(m.CompanyFound).all()}
    assert set(found) == {"Sample College", "Other College"}
    assert review.sources(found["Sample College"].extra) == [
        "https://www.openstreetmap.org/node/1", "https://www.wikidata.org/wiki/Q1",
    ]  # fmt: skip
    session.refresh(run)
    assert "OpenStreetMap 1, Wikidata 1" in run.alert
