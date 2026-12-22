"""Areas and distances, follow-up answers, OpenStreetMap, confidence, search and pages. No network."""

from datetime import datetime

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from cargoflow_shared.adapters import AdapterError
from fastapi.testclient import TestClient
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb, rows, statuses
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.adapters import ProviderAccessError
from app.adapters.web.fetch import SafeFetcher
from app.adapters.web.osm import OpenStreetMap, Place, query_for, tags_for
from app.brief import SearchBrief, from_conversation, from_message
from app.kit import order_reply
from app.main import app
from app.services import confidence, general, web_pipeline
from app.services.runner import Runner
from test_general_search import org


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Find colleges near Adyar, Chennai.", {"what": "colleges", "area": "Adyar", "city": "Chennai"}),
        ("Find 20 hospitals in Coimbatore.", {"what": "hospitals", "city": "Coimbatore", "limit": 20}),
        ("Find hotels within 5 km of T Nagar.", {"what": "hotels", "area": "T Nagar", "radius_km": 5.0}),
        ("Find freight forwarders in Mumbai.", {"what": "freight forwarders", "city": "Mumbai"}),
        ("find schools within 3km of Velachery, Chennai", {"what": "schools", "area": "Velachery", "city": "Chennai", "radius_km": 3.0}),
        ("find restaurants around Anna Nagar in Chennai", {"what": "restaurants", "area": "Anna Nagar", "city": "Chennai"}),
        ("find 5 IT companies near Madurai", {"what": "it companies", "city": "Madurai", "limit": 5}),
        ("find near Adyar, Chennai", {"area": "Adyar", "city": "Chennai"}),
    ],
)  # fmt: skip
def test_areas_and_distances_are_understood(text, expected) -> None:
    assert from_message(text) == expected


@pytest.mark.parametrize("what", ["schools", "hotels", "restaurants", "manufacturers", "manufacturing companies", "real estate businesses", "IT companies"])
def test_many_kinds_of_organisation(what) -> None:
    reply = order_reply(from_message(f"find 5 {what} in Pune"))
    assert reply["action"]["args"] == {"what": what.casefold(), "city": "Pune", "limit": 5}


@pytest.mark.parametrize(
    "text,question",
    [
        ("Find hotels within 5 km of T Nagar", "Which city is T Nagar in?"),
        ("find hospitals", "Which Indian city"),
        ("find near Adyar, Chennai", "What kind of organisation"),
    ],
)
def test_missing_information_is_asked_for(text, question) -> None:
    reply = order_reply(from_message(text))
    assert question in reply["summary"] and "action" not in reply


@pytest.mark.parametrize(
    "said,expected",
    [
        (["find hotels", "Chennai"], {"what": "hotels", "city": "Chennai"}),
        (["find hotels within 5 km of T Nagar", "it's in Chennai"], {"what": "hotels", "area": "T Nagar", "radius_km": 5.0, "city": "Chennai"}),
        (["find hotels", "T Nagar", "Chennai"], {"what": "hotels", "area": "T Nagar", "city": "Chennai"}),
        (["find near Adyar, Chennai", "colleges"], {"area": "Adyar", "city": "Chennai", "what": "colleges"}),
        (["find hotels", "find schools in Pune"], {"what": "schools", "city": "Pune"}),
    ],
)  # fmt: skip
def test_an_answer_finishes_the_earlier_order(said, expected) -> None:
    assert from_conversation(said) == expected


def test_talk_is_not_taken_as_an_answer() -> None:
    assert from_conversation(["find hotels in Chennai", "thanks"]) is None
    assert from_conversation(["hello"]) is None


# --- OpenStreetMap ---


def element(number, name, **tags):
    return {"type": "node", "id": number, "lat": 13.0 + number / 1000, "lon": 80.25, "tags": {"name": name, "amenity": "hospital", **tags}}


ELEMENTS = [
    element(1, "Kaveri Hospital", website="https://kaverihospital.in/", phone="+91 44 2345 6789"),
    element(2, "Palar Nursing Home", phone="+91 44 2000 0002", **{"addr:street": "3 Beach Road", "addr:city": "Chennai"}),
    element(3, "Vaigai Hospital", website="https://facebook.com/vaigai"),
]


def osm(elements=ELEMENTS, *, overpass=200, seen=None, redis=None):
    async def no_wait(_):
        pass

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if "nominatim" in request.url.host:
            return httpx.Response(200, json=[{"lat": "13.0", "lon": "80.25"}])
        return httpx.Response(overpass, json={"elements": elements})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return OpenStreetMap("https://nominatim.test", "https://overpass.test/api", redis, client=client, sleep=no_wait)


async def test_places_are_read_and_the_request_is_identified() -> None:
    seen: list = []
    spent: list = []
    found = await osm(seen=seen).places(["hospital"], "Chennai", "Adyar", None, 20, spent.append)
    assert [p.name for p in found][0] == "Kaveri Hospital" and spent == ["nominatim", "overpass"]
    assert all(r.headers["User-Agent"].startswith("CargoFlow") for r in seen)
    assert "Adyar%2C+Chennai%2C+India" in str(seen[0].url) or "Adyar, Chennai, India" in seen[0].url.params["q"]
    assert "around%3A2000" in seen[1].content.decode()


async def test_a_busy_server_is_tried_twice_then_reported() -> None:
    seen: list = []
    with pytest.raises(AdapterError, match="returned 429"):
        await osm(overpass=429, seen=seen).places(["hospital"], "Chennai", None, 5, 20, lambda _: None)
    assert len(seen) == 3


async def test_answers_are_cached(redis, prefix) -> None:
    seen: list = []
    source = osm(seen=seen, redis=redis)
    source._prefix = prefix
    for _ in range(2):
        await source.places(["hospital"], "Chennai", None, None, 20, lambda _: None)
    assert len(seen) == 2


def test_a_kind_cannot_write_its_own_query() -> None:
    query = query_for(['x"];node(1);'], 13.0, 80.0, 1, 5)
    assert 'node(1)' not in query and '"name"~"xnode1"' in query


# --- a whole run ---


@pytest.fixture
def run(engine, session, redis, prefix):
    async def go(brief, places, search=None, web=None, city="Chennai"):
        row = m.ResearchRun(trigger="manual", status="running", adapter_mode="web")
        session.add(row)
        session.commit()
        await web_pipeline.execute_web_run(
            engine, row.id, web_settings(extractor="rules", osm_enabled=True), city, redis,
            search or FakeSearch(), web or FakeWeb(), FakeAI(), prefix=prefix, brief=brief, places=places,
        )  # fmt: skip
        session.expire_all()
        return session.get_one(m.ResearchRun, row.id)

    return go


HOSPITAL = org("kaverihospital.in", "Kaveri Hospital", "We are a multispeciality hospital.")


async def test_map_listings_are_saved_and_only_the_website_verifies(run, session) -> None:
    done = await run(SearchBrief(what="hospitals"), osm(), web=FakeWeb(HOSPITAL))
    assert done.status == "completed" and "Saved 3 (at most 10 a run)" in done.alert
    saved = {r.name: r for r in rows(session)}
    assert set(saved) == {"Kaveri Hospital", "Palar Nursing Home", "Vaigai Hospital"}
    assert sorted(statuses(session)) == ["Enriched", "Needs review", "Needs review"]
    checked = saved["Kaveri Hospital"].extra["fields"]
    assert checked["phone"]["status"] == "verified" and checked["phone"]["also_listed_in"].endswith("/node/1")
    assert checked["address"]["value"] == "12 Anna Salai, Chennai 600002, India."
    listed = saved["Palar Nursing Home"].extra["fields"]
    assert {f["status"] for f in listed.values()} <= {"unverified", "not_found"}
    assert listed["email"] == {"status": "not_found", "value": None, "source_url": None}
    assert saved["Vaigai Hospital"].domain is None


async def test_confidence_is_higher_with_a_confirmed_website(run, session) -> None:
    await run(SearchBrief(what="hospitals"), osm(), web=FakeWeb(HOSPITAL))
    scores = {r.name: confidence.score(r.extra) for r in rows(session)}
    assert scores["Kaveri Hospital"][0] > scores["Palar Nursing Home"][0] > scores["Vaigai Hospital"][0] > 0
    assert any("own website" in reason for reason in scores["Kaveri Hospital"][1])
    assert confidence.score(None) == (None, [])


async def test_a_second_run_saves_nothing_twice(run, session) -> None:
    for _ in range(2):
        await run(SearchBrief(what="hospitals"), osm(), web=FakeWeb(HOSPITAL))
    assert len(rows(session)) == 3


async def test_the_same_phone_is_one_organisation(run, session) -> None:
    twins = [element(1, "Palar Clinic", phone="+91 44 2000 0009"), element(2, "Palar Clinic Annexe", phone="044 2000 0009")]
    await run(SearchBrief(what="hospitals"), osm(twins))
    assert statuses(session) == ["Needs review", "Duplicate"]


async def test_the_requested_count_is_kept(run, session) -> None:
    done = await run(SearchBrief(what="hospitals", limit=1), osm(), web=FakeWeb(HOSPITAL))
    assert len(rows(session)) == 1 and done.alert == "New results by source: OpenStreetMap 1, Web search 0."


async def test_with_the_map_down_the_web_search_carries_on(run, session) -> None:
    done = await run(SearchBrief(what="hospitals"), osm(overpass=500), FakeSearch(["https://kaverihospital.in/"]), FakeWeb(HOSPITAL))
    assert done.status == "completed" and "OpenStreetMap was unavailable" in done.alert
    assert statuses(session) == ["Enriched"]


async def test_with_web_search_down_the_map_results_are_kept(run, session) -> None:
    done = await run(SearchBrief(what="hospitals"), osm(), FakeSearch(error=ProviderAccessError("SearXNG is not reachable.")))
    assert done.status == "completed" and "Web search was unavailable" in done.alert and len(rows(session)) == 3


async def test_with_both_down_the_run_fails_and_saves_nothing(run, session) -> None:
    done = await run(SearchBrief(what="hospitals"), osm(overpass=500), FakeSearch(error=ProviderAccessError("SearXNG is not reachable.")))
    assert done.status == "failed" and rows(session) == []
    assert "OpenStreetMap was unavailable" in done.alert and "SearXNG is not reachable" in done.alert


async def test_a_distance_search_is_never_answered_by_a_web_search(run, session) -> None:
    search = FakeSearch(["https://kaverihospital.in/"])
    done = await run(SearchBrief(what="hospitals", radius_km=5, area="Adyar"), osm(overpass=500), search, FakeWeb(HOSPITAL))
    assert done.status == "failed" and search.calls == 0 and rows(session) == []


def test_a_website_must_mention_the_area() -> None:
    assert general.check(HOSPITAL, SearchBrief(what="hospitals", area="Adyar"), "Chennai") is None
    assert general.check(HOSPITAL, SearchBrief(what="hospitals", area="Anna Salai"), "Chennai")


async def test_a_dropped_connection_is_tried_once_more() -> None:
    calls = []

    def handle(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("dropped")
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<p>ok</p>")

    async def resolver(host):
        return ["93.184.216.34"]

    fetcher = SafeFetcher(resolver, httpx.MockTransport(handle))
    assert (await fetcher.get("https://example.in/"))[1] == 200 and len(calls) == 2


# --- the API ---


@pytest.fixture
def client(engine, session):
    session.add(m.ResearchRun(id=1, trigger="chat", status="completed", adapter_mode="web", query={"what": "hotels", "city": "Chennai"}))
    session.flush()
    for i in range(1, 26):
        session.add(m.CompanyFound(
            id=i, run_id=1, source="web", external_id=str(i), name=f"Hotel Number {i}" if i != 7 else "100% Stay",
            city="Chennai", found_at=datetime(2026, 12, 16, 6, i),
            extra={"checked_at": "2026-12-16T06:00:00+00:00", "fields": {
                "phone": {"status": "unverified", "value": f"+9144000000{i:02d}", "source_url": "https://www.openstreetmap.org/node/1"}}},
        ))  # fmt: skip
        session.flush()
        session.add(m.ResearchResult(company_id=i, run_id=1, status="Needs review", review_status="approved" if i <= 3 else None))
    session.commit()
    old = app.state.runner
    app.state.runner = Runner(web_settings(), engine=engine)
    with TestClient(app) as test_client:
        yield test_client
    app.state.runner = old


def page(client, **params):
    return client.get("/results", params={"from": "2026-12-16", "to": "2026-12-16", "mode": "web", **params}).json()


def test_results_come_in_pages(client) -> None:
    first, last = page(client, page_size=10), page(client, page_size=10, page=3)
    assert (first["total"], len(first["items"]), len(last["items"])) == (25, 10, 5)
    assert first["approved_unsent"] == [1, 2, 3]
    row = first["items"][0]
    assert row["confidence"] == 4 and row["sources"] == ["https://www.openstreetmap.org/node/1"] and row["retrieved_at"]


def test_results_can_be_searched_and_filtered(client) -> None:
    assert page(client, q="100%")["total"] == 1
    assert page(client, q="nothing like this")["total"] == 0
    assert page(client, review="approved")["total"] == 3
    assert page(client, review="open")["total"] == 22


def test_history_shows_what_was_asked_for(client) -> None:
    (entry,) = client.get("/runs?mode=web").json()
    assert entry["query"] == {"what": "hotels", "city": "Chennai"}


# --- every kind of organisation ---

CATEGORIES = [
    "colleges", "universities", "schools", "hospitals", "clinics", "healthcare centres", "hotels", "restaurants",
    "freight forwarders", "CHAs", "NVOCCs", "3PL companies", "IT companies", "software firms", "manufacturers",
    "factories", "real estate companies", "retail businesses", "wholesale businesses", "courier companies",
    "delivery companies",
]  # fmt: skip


@pytest.mark.parametrize("what", CATEGORIES)
async def test_every_listed_category_runs_end_to_end(run, session, what) -> None:
    seen: list = []
    listing = [element(1, "Palar Place", phone="+91 44 2000 0002")]
    done = await run(SearchBrief(what=what), osm(listing, seen=seen))
    assert done.status == "completed" and statuses(session) == ["Needs review"]
    (saved,) = rows(session)
    assert saved.extra["searched_for"] == what.casefold() and saved.extra["coordinates"]["lat"] > 13
    assert tags_for(general.terms(what.casefold())), "a map tag, not a search by name"


def test_several_kinds_and_unknown_kinds() -> None:
    assert ("amenity", "college") in tags_for(general.terms("colleges and universities"))
    assert '"name"~"astrologer"' in query_for(general.terms("astrologers"), 13.0, 80.0, 1, 5)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Find 20 colleges near Adyar, Chennai.", {"what": "colleges", "limit": 20, "area": "Adyar", "city": "Chennai"}),
        ("Find 10 hospitals in Coimbatore.", {"what": "hospitals", "limit": 10, "city": "Coimbatore"}),
        ("Find hotels near Bangalore airport.", {"what": "hotels", "area": "Bangalore airport", "city": "Bangalore"}),
        ("Find logistics companies in Mumbai.", {"what": "logistics companies", "city": "Mumbai"}),
        ("Find IT companies in Hyderabad.", {"what": "it companies", "city": "Hyderabad"}),
        ("Find manufacturers in Pune.", {"what": "manufacturers", "city": "Pune"}),
        ("find resorts in Ooty", {"what": "resorts", "city": "Ooty"}),
        ("find hotels in Pune with phone numbers and website", {"what": "hotels", "city": "Pune", "require": ["website", "phone"]}),
        ("find schools with email in Pune", {"what": "schools", "city": "Pune", "require": ["email"]}),
    ],
)  # fmt: skip
def test_the_requests_from_the_brief(text, expected) -> None:
    assert from_message(text) == expected


async def test_only_organisations_with_what_was_required_are_saved(run, session) -> None:
    await run(SearchBrief(what="hospitals", require=["phone"]), osm())
    assert {r.name for r in rows(session)} == {"Kaveri Hospital", "Palar Nursing Home"}


async def test_a_town_without_a_pin_list_is_searched_and_left_for_review(run, session) -> None:
    done = await run(SearchBrief(what="hospitals"), osm(), city="Ooty")
    assert done.status == "completed" and set(statuses(session)) == {"Needs review"}


async def test_the_next_map_server_is_tried_when_one_is_down() -> None:
    hosts: list = []

    async def no_wait(_):
        pass

    def handle(request):
        hosts.append(request.url.host)
        if "nominatim" in request.url.host:
            return httpx.Response(200, json=[{"lat": "13.0", "lon": "80.25"}])
        if request.url.host == "one.test":
            return httpx.Response(502)
        return httpx.Response(200, json={"elements": ELEMENTS})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    source = OpenStreetMap("https://nominatim.test", "https://one.test/a,https://two.test/a", client=client, sleep=no_wait)
    assert len(await source.places(["hospital"], "Chennai", None, None, 20, lambda _: None)) == 3
    assert hosts == ["nominatim.test", "one.test", "two.test"]


@pytest.mark.parametrize("bad", [
    httpx.Response(200, text="<html>The server is busy</html>"),
    httpx.Response(200, json={"elements": [], "remark": "runtime error: Query timed out"}),
])  # fmt: skip
async def test_a_bad_answer_from_a_map_server_moves_on(bad: httpx.Response) -> None:
    async def no_wait(_):
        pass

    def handle(request):
        if "nominatim" in request.url.host:
            return httpx.Response(200, json=[{"lat": "13.0", "lon": "80.25"}])
        return bad if request.url.host == "one.test" else httpx.Response(200, json={"elements": ELEMENTS})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    source = OpenStreetMap("https://nominatim.test", "https://one.test/a,https://two.test/a", client=client, sleep=no_wait)
    assert len(await source.places(["hospital"], "Chennai", None, None, 20, lambda _: None)) == 3


async def test_the_map_works_with_websites_switched_off(run, session, engine) -> None:
    web = FakeWeb(HOSPITAL)
    row = m.ResearchRun(trigger="manual", status="running", adapter_mode="web")
    session.add(row)
    session.commit()
    settings = web_settings(extractor="rules", osm_enabled=True, websites_enabled=False)
    await web_pipeline.execute_web_run(
        engine, row.id, settings, "Chennai", FakeAsyncRedis(), FakeSearch(["https://kaverihospital.in/"]), web,
        FakeAI(), brief=SearchBrief(what="hospitals"), places=osm(),
    )  # fmt: skip
    session.expire_all()
    assert web.visited == [] and set(statuses(session)) == {"Needs review"}


@pytest.mark.parametrize("title", ["helpdesk@college.edu.in", "zilineslogistics/", "PMJAYHospitals.com", "CGHS Empanelled Hospitals List", "ICF CALENDAR - 2026"])
def test_a_page_heading_is_not_a_name(title: str) -> None:
    assert general._NOT_A_NAME.search(title)


def test_real_names_are_allowed() -> None:
    for name in ("Hotel Pandian", "CSI Rainy Hospital", "Queen Mary's College", "M.O.P. Vaishnav College"):
        assert not general._NOT_A_NAME.search(name)


def test_a_foreign_listing_is_left_out() -> None:
    place = lambda website, phone: Place("node/1", "X", 17.4, 78.4, 1.0, "office=it", website, None, phone, None)
    assert web_pipeline._abroad(place("https://x.com.pk/", None)) and web_pipeline._abroad(place(None, "+92 332 000"))
    assert not web_pipeline._abroad(place("x.co.in", "+91 40 1234")) and not web_pipeline._abroad(place(None, "040 1234"))


@pytest.mark.parametrize("what", ["hospitals", "hotels", "colleges", "IT companies", "manufacturers", "freight forwarders"])
@pytest.mark.parametrize("says", ["The leading business directory in India.", "List your company with us today.",
                                  "We are a marketplace for buyers and sellers."])  # fmt: skip
def test_a_directory_is_skipped_for_every_kind(what: str, says: str) -> None:
    site = org("samplehub.in", "Sample Hub", f"We are {what}. {says}")
    assert general.is_listing_site(site)
    assert general.check(site, SearchBrief(what=what), "Chennai") is None


def test_an_organisations_own_site_is_not_a_directory() -> None:
    about = "We are a hospital. Search our doctor directory. We also sell on a marketplace and grow your business."
    assert not general.is_listing_site(org("kaverihospital.in", "Kaveri Hospital", about))


def test_a_site_that_calls_itself_a_marketplace_is_skipped() -> None:
    assert general.is_listing_site(org("cargolink.in", "Cargolink", "Cargolink is a global freight marketplace."))


async def test_a_listed_website_that_cannot_be_opened_is_kept_and_unverified(run, session) -> None:
    closed = element(4, "Closed Hospital", website="https://closedhospital.in/", phone="+91 44 2000 0004")
    await run(SearchBrief(what="hospitals"), osm([ELEMENTS[0], closed]), web=FakeWeb(HOSPITAL))
    saved = {r.name: r.extra for r in rows(session)}
    assert saved["Closed Hospital"]["website_not_opened"]
    assert saved["Closed Hospital"]["fields"]["website"]["value"] == "https://closedhospital.in/"  # source kept
    assert confidence.level(saved["Closed Hospital"], None)[0] == "unverified"
    assert "website_not_opened" not in saved["Kaveri Hospital"]
