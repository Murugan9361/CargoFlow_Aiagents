"""Areas, follow-up answers, confidence, the API and pages for every kind of organisation. No network."""

from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from test_general_search import org
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb, rows, statuses  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.adapters.web.fetch import SafeFetcher
from app.brief import SearchBrief, from_conversation, from_message
from app.kit import order_reply
from app.main import app
from app.services import confidence, general, web_pipeline
from app.services.runner import Runner

"""Areas and distances, follow-up answers, OpenStreetMap, confidence, search and pages. No network."""


@pytest.mark.parametrize("what", ["schools", "hotels", "restaurants", "manufacturers", "manufacturing companies", "real estate businesses", "IT companies"])
def test_many_kinds_of_organisation(what) -> None:
    reply = order_reply(from_message(f"find 5 {what} in Pune"))
    assert reply["action"]["args"] == {"what": what.casefold(), "city": "Pune", "limit": 5}


@pytest.mark.parametrize(
    "text,question",
    [
        ("Find hotels near T Nagar", "Which city is T Nagar in?"),
        ("find hospitals", "Where should I search for hospitals?"),
        ("find near Adyar, Chennai", "What kind of organisation"),
    ],
)
def test_missing_information_is_asked_for(text, question) -> None:
    reply = order_reply(from_message(text))
    assert question in reply["summary"] and "action" not in reply


def test_talk_is_not_taken_as_an_answer() -> None:
    assert from_conversation(["find hotels in Chennai", "thanks"]) is None
    assert from_conversation(["hello"]) is None


HOSPITAL = org("kaverihospital.in", "Kaveri Hospital", "We are a multispeciality hospital.")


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


def page(client, **params):
    return client.get("/results", params={"from": "2026-12-16", "to": "2026-12-16", "mode": "web", **params}).json()


def test_results_can_be_searched_and_filtered(client) -> None:
    assert page(client, q="100%")["total"] == 1
    assert page(client, q="nothing like this")["total"] == 0
    assert page(client, review="approved")["total"] == 3
    assert page(client, review="open")["total"] == 22


def test_history_shows_what_was_asked_for(client) -> None:
    (entry,) = client.get("/runs?mode=web").json()
    assert entry["query"] == {"what": "hotels", "city": "Chennai"}


CATEGORIES = [
    "colleges", "universities", "schools", "hospitals", "clinics", "healthcare centres", "hotels", "restaurants",
    "freight forwarders", "CHAs", "NVOCCs", "3PL companies", "IT companies", "software firms", "manufacturers",
    "factories", "real estate companies", "retail businesses", "wholesale businesses", "courier companies",
    "delivery companies",
]  # fmt: skip


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Find 20 colleges near Adyar, Chennai.", {"what": "colleges", "limit": 20, "area": "Adyar", "city": "Chennai"}),
        ("Find 10 hospitals in Coimbatore.", {"what": "hospitals", "limit": 10, "city": "Coimbatore"}),
        ("Find hotels near Bangalore airport.", {"what": "hotels", "area": "Bangalore airport"}),  # no list of cities says which city a landmark is in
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


@pytest.mark.parametrize("title", ["helpdesk@college.edu.in", "zilineslogistics/", "PMJAYHospitals.com", "CGHS Empanelled Hospitals List", "ICF CALENDAR - 2026"])
def test_a_page_heading_is_not_a_name(title: str) -> None:
    assert general._NOT_A_NAME.search(title)


def test_real_names_are_allowed() -> None:
    for name in ("Hotel Pandian", "CSI Rainy Hospital", "Queen Mary's College", "M.O.P. Vaishnav College"):
        assert not general._NOT_A_NAME.search(name)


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




@pytest.mark.parametrize(
    "text,expected",
    [
        ("Find colleges near Adyar, Chennai.", {"what": "colleges", "area": "Adyar", "city": "Chennai"}),
        ("IT companies in guindy, chennai", {"what": "it companies", "area": "Guindy", "city": "Chennai"}),
        ("find IT companies in Guindy, Chennai", {"what": "it companies", "area": "Guindy", "city": "Chennai"}),
        ("collect the IT Company data for Guindy in Chennai", {"what": "it companies", "area": "Guindy", "city": "Chennai"}),
        ("Find 20 hospitals in Coimbatore.", {"what": "hospitals", "city": "Coimbatore", "limit": 20}),
    ],
)  # fmt: skip
def test_areas_are_understood(text, expected) -> None:
    assert from_message(text) == expected
