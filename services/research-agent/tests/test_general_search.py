"""A search for any kind of organisation: the brief, verification, a whole run, the API and the chat."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb, rows, run_web, statuses  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.adapters.web.fetch import Page, Site, _Reader
from app.brief import SearchBrief, from_message
from app.kit import order_reply
from app.main import app
from app.services import confidence, dedupe, general, verify, web_pipeline
from app.services.runner import NotConfigured, Runner
from cargoflow_shared.agent_kit.schemas import AgentReply

FILLER = (
    "Our team answers every enquiry on the same working day and has served families and businesses for many years. "
    "Visitors are welcome from Monday to Saturday. Call +91 44 2345 6789."
)
OFFICE = "12 Anna Salai, Chennai 600002, India."


def org(domain, name, about, *, office=OFFICE, title=None, body=FILLER):
    text = "\n".join((title or name, name, about, body, office))
    return Site(domain, (Page(f"https://{domain}/", text, title=title or name),))


HOSPITAL = org("kaverihospital.in", "Kaveri Hospital", "We are a multispeciality hospital.")
COLLEGE = org("vaigaicollege.ac.in", "Vaigai College of Arts and Science", "Admissions are open.")


def check(site, what="hospitals", city="Chennai", **brief):
    return general.check(site, SearchBrief(what=what, **brief), city)


# --- reading the order ---


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Find 10 colleges in Coimbatore", {"what": "colleges", "city": "Coimbatore", "limit": 10}),
        ("search for dental clinics in Chennai.", {"what": "dental clinics", "city": "Chennai"}),
        (
            "Please list hotels near Madurai excluding lodges",
            {"what": "hotels", "area": "Madurai", "exclude": ["lodges"]},  # "near X": X is an area until a place lookup says more
        ),
        ("find me the best 5 software companies in Pune", {"what": "software companies", "city": "Pune", "limit": 5, "ranking": "best"}),
        (
            "check hospitals on these websites: https://a.in www.b.in",
            {"what": "hospitals", "websites": ["https://a.in", "www.b.in"]},
        ),
        ("find cost accountants in Delhi", {"what": "cost accountants", "city": "Delhi"}),
    ],
)
def test_a_work_order_is_read_from_the_message(text, expected) -> None:
    assert from_message(text) == expected


@pytest.mark.parametrize("text", ["hello", "what did you find today?", "pass LEAD-1 -> outreach", "find it", ""])
def test_other_messages_are_not_orders(text) -> None:
    assert from_message(text) is None


def test_chat_asks_for_a_city_and_starts_nothing() -> None:
    reply = order_reply({"what": "hotels"})
    assert "city" in reply["summary"] and "action" not in reply


def test_chat_uses_ten_when_no_number_is_given_and_says_so() -> None:
    reply = order_reply({"what": "hotels", "city": "Chennai"})
    assert "How many" not in reply["summary"] and "default of 10" in reply["summary"]
    assert reply["action"]["args"]["limit"] == 10


def test_chat_asks_the_service_to_start_and_passes_nothing_on() -> None:
    reply = order_reply({"what": "hotels", "city": "Chennai", "limit": 3})
    assert reply["action"] == {"name": "start_run", "args": {"what": "hotels", "city": "Chennai", "limit": 3}}
    assert "suggested_next" not in reply


@pytest.mark.parametrize("what", ["companies", "  ", "ab", "x" * 33])
def test_a_brief_must_name_a_kind_of_organisation(what) -> None:
    with pytest.raises(ValueError):
        SearchBrief(what=what)


def test_websites_are_tidied_and_bad_ones_refused() -> None:
    assert SearchBrief(what="hotels", websites=["a.in", "https://a.in"]).websites == ["https://a.in"]
    with pytest.raises(ValueError):
        SearchBrief(what="hotels", websites=["ftp://a.in/x"])


# --- verification ---


def test_an_organisation_that_says_what_it_is_is_enriched() -> None:
    company = check(HOSPITAL)
    assert (company.name, company.status(), company.business_type) == ("Kaveri Hospital", "Enriched", "hospitals")
    assert company.evidence("Chennai")["searched_for"] == "hospitals"


def test_a_college_is_recognised_by_its_name_on_an_ac_in_domain() -> None:
    company = check(COLLEGE, "colleges")
    assert company.status() == "Enriched" and company.type_evidence == company.name
    assert verify.is_company_domain("vaigaicollege.ac.in", any_organisation=True)
    assert not verify.is_company_domain("vaigaicollege.ac.in")


def test_a_supplier_to_hospitals_is_not_verified_as_a_hospital() -> None:
    supplier = org(
        "medfurn.in", "Medfurn Hospital Furniture Private Limited", "We are suppliers of beds for every hospital."
    )
    company = check(supplier)
    assert company is None or company.status() == "Needs review"


def test_a_mention_only_needs_review() -> None:
    hotel = org(
        "savera.in",
        "Savera Residency",
        "Comfortable rooms in the heart of the city.",
        body=FILLER + " Hotel booking desk.",
    )
    company = check(hotel, "hotels")
    assert company.status() == "Needs review" and not company.type_verified


@pytest.mark.parametrize(
    "site",
    [
        org("kaverihospital.in", "Kaveri Hospital", "We are a hospital.", office="We treat patients from Chennai."),
        Site(
            "kaverihospital.in",
            (
                Page(
                    "https://kaverihospital.in/",
                    f"Kaveri Hospital\nWe are a hospital.\nVisit us in India at our campus. {'Care. ' * 60}\n{OFFICE}",
                    title="Kaveri Hospital",
                ),
            ),
        ),
    ],
    ids=["no-city-address", "no-contact"],
)
def test_a_missing_proof_needs_review(site) -> None:
    assert check(site).status() == "Needs review"


@pytest.mark.parametrize(
    "site,what",
    [
        (HOSPITAL, "hotels"),
        (org("medlist.in", "Medlist Hospital Guide", "We are a directory of every hospital."), "hospitals"),
        (org("unrelated-domain.in", "Kaveri Hospital", "We are a hospital."), "hospitals"),
    ],
    ids=["wrong-kind", "directory", "name-does-not-own-the-domain"],
)
def test_what_is_not_saved_at_all(site, what) -> None:
    assert check(site, what) is None


def test_excluded_words_rule_an_organisation_out() -> None:
    assert check(HOSPITAL, exclude=["multispeciality"]) is None


def test_without_a_city_the_location_is_not_required() -> None:
    company = check(org("kaverihospital.in", "Kaveri Hospital", "We are a hospital.", office=""), city=None)
    assert company.status() == "Enriched" and company.city_source is None


def test_the_page_title_and_site_name_are_read() -> None:
    reader = _Reader()
    reader.feed('<head><title>Kaveri Hospital | Home</title><meta property="og:site_name" content="Kaveri"></head>')
    assert (reader.title, reader.site_name) == ("Kaveri Hospital | Home", "Kaveri")


# --- whole runs ---


@pytest.fixture
def general_run(engine, session, redis, prefix):
    async def go(brief, web, search=None, city="Chennai") -> m.ResearchRun:
        run = m.ResearchRun(trigger="manual", adapter_mode="web")
        session.add(run)
        session.commit()
        ai = FakeAI()
        await web_pipeline.execute_web_run(
            engine, run.id, web_settings(), city, redis, search, web, ai, prefix=prefix, brief=brief
        )
        assert ai.calls == 0  # a general search never asks a model
        session.expire_all()
        return session.get_one(m.ResearchRun, run.id)

    return go


async def test_a_search_saves_enriched_and_needs_review(general_run, session) -> None:
    other_number = FILLER.replace("2345 6789", "2345 1111")
    unsure = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=other_number)
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL, unsure), search)
    assert run.status == "completed" and statuses(session) == ["Enriched", "Needs review"]


async def test_given_websites_are_checked_without_any_search(general_run, session) -> None:
    brief = SearchBrief(what="hospitals", websites=["https://kaverihospital.in/"])
    await general_run(brief, FakeWeb(HOSPITAL), search=None, city=None)
    assert [r.name for r in rows(session)] == ["Kaveri Hospital"]
    assert session.scalar(select(func.count(m.CreditUsage.id))) == 0


async def test_the_brief_limit_is_respected(general_run, session) -> None:
    second = org("palarhospital.in", "Palar Hospital", "We are a hospital.")
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    await general_run(SearchBrief(what="hospitals", limit=1), FakeWeb(HOSPITAL, second), search)
    assert len(rows(session)) == 1


async def test_an_empty_result_says_what_was_searched(general_run) -> None:
    run = await general_run(SearchBrief(what="hotels"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    assert run.alert == (
        "No new organisations matching 'hotels' could be confirmed in Chennai. "
        "1 websites were looked at and none could be confirmed: 1 its website never mentions hotels."
    )


# --- starting a run ---


class StubRunner(Runner):
    async def is_enabled(self) -> bool:
        return True

    def _execute(self, run_id, city=None, brief=None) -> None:
        self.executed = (city, brief)


async def test_websites_need_neither_search_setup_nor_a_city(engine) -> None:
    runner = StubRunner(web_settings(searxng_url=""), engine=engine)
    brief = SearchBrief(what="hotels", websites=["a.in"])
    await runner.start("manual", brief=brief)
    await asyncio.gather(*runner._tasks)
    assert runner.executed == (None, brief)


@pytest.fixture
def api(engine):
    original = app.state.runner
    app.state.runner = StubRunner(web_settings(), engine=engine)
    yield TestClient(app)
    app.state.runner = original


def test_the_api_accepts_a_brief(api) -> None:
    assert api.post("/runs", json={"what": "colleges", "city": "Chennai"}).status_code == 202


@pytest.mark.parametrize(
    "body",
    [
        {"what": "companies", "city": "Chennai"},
        {"limit": 2, "city": "Chennai"},
        {"what": "hotels", "websites": ["nonsense"]},
    ],
)
def test_the_api_explains_a_bad_brief(api, body) -> None:
    assert api.post("/runs", json=body).status_code == 422


def test_general_categories_appear_in_the_chart_data(api, session) -> None:
    session.add(m.ResearchRun(id=1, trigger="manual", status="completed", adapter_mode="web"))
    session.flush()
    session.add(m.CompanyFound(id=1, run_id=1, source="web", external_id="1", name="Kaveri Hospital"))
    session.flush()
    session.add(m.CompanyEnrichment(company_id=1, business_type="hospitals"))
    session.add(m.ResearchResult(company_id=1, run_id=1, status="Enriched"))
    session.commit()
    types = api.get("/by-business-type").json()
    assert types == [{"business_type": "hospitals", "count": 1}]  # the kinds found, and no fixed list of industries


@pytest.mark.parametrize(
    "what,singular", [("clinics", "clinic"), ("dental clinics", "dental clinic"), ("logistics", "logistics")]
)
def test_plurals_are_understood(what, singular) -> None:
    assert general.terms(what)[0] == singular


@pytest.mark.parametrize(
    "domain,what,title,body,name",
    [
        (
            "kaverihospital.in",
            "hospitals",
            "Best Hospital in Chennai | Kaveri Hospital",
            "Kaveri Hospital\nWe are a hospital.",
            "Kaveri Hospital",
        ),
        (
            "smilecare.in",
            "dental clinics",
            "Best Dental Clinic in Chennai",
            "Smile Care\nWe are a dental clinic.",
            "Smile Care",
        ),
        (
            "hotelsavera.com",
            "hotels",
            "Hotels in Chennai - Book Now",
            "Hotel Savera\nWelcome to Hotel Savera.",
            "Hotel Savera",
        ),
        ("loyolacollege.edu", "colleges", "Home - Loyola College", "Loyola College is a college.", "Loyola College"),
    ],
)
def test_the_name_is_not_an_advertising_slogan(domain, what, title, body, name) -> None:
    site = Site(domain, (Page(f"https://{domain}/", f"{title}\n{body}\n{FILLER}\n{OFFICE}", title=title),))
    assert check(site, what).name == name


def test_a_page_with_only_a_slogan_saves_nothing() -> None:
    assert check(org("bookingnow.in", "Best Hospital in Chennai", "We are a hospital.")) is None


# --- verification levels and duplicates ---


def evidence(*confirmed, website="https://kaverihospital.in/", **listed):
    names = ("company_name", "website", "location", "address", "business_type", "email", "phone")
    fields = {n: {"status": verify.NOT_FOUND, "value": None, "source_url": None} for n in names}
    for name in confirmed:
        fields[name] = {"status": verify.VERIFIED, "value": "x", "source_url": website}
    fields["website"] = {"status": verify.VERIFIED, "value": website, "source_url": website}
    for name, value in listed.items():
        fields[name] = {"status": verify.UNVERIFIED, "value": value, "source_url": "https://map.example/1"}
    return {"fields": fields}


ALL = ("company_name", "business_type", "location", "phone")


def test_verified_needs_name_kind_city_and_contact_from_the_own_website() -> None:
    assert confidence.level(evidence(*ALL), None)[0] == "verified"
    for missing in ALL:
        got, why = confidence.level(evidence(*(f for f in ALL if f != missing)), None)
        assert got == "partial", missing
        assert why[1].startswith("Not confirmed")


def test_being_found_by_a_search_is_not_enough() -> None:
    listed = evidence(company_name="Kaveri Hospital", phone="+914423456789")
    listed["fields"]["website"]["status"] = verify.UNVERIFIED
    assert confidence.level(listed, None)[0] == "unverified"
    assert confidence.level({}, None)[0] == "unverified"


def test_two_listings_agreeing_is_only_partial() -> None:
    listed = evidence(company_name="Kaveri Hospital")
    listed["fields"]["company_name"]["also_listed_in"] = "https://www.wikidata.org/wiki/Q1"
    assert confidence.level(listed, None)[0] == "partial"


def test_a_website_that_could_not_be_opened_is_unverified() -> None:
    listed = evidence(company_name="Kaveri Hospital") | {"website_not_opened": True}
    listed["fields"]["company_name"]["also_listed_in"] = "https://www.wikidata.org/wiki/Q1"
    got, why = confidence.level(listed, None)
    assert got == "unverified" and "could not be opened" in why[0]


def test_a_directory_is_never_the_own_website() -> None:
    page = evidence(*ALL, website="https://www.justdial.com/chennai/kaveri")
    assert confidence.level(page, None)[0] == "unverified"
    value, why = confidence.score(page)
    assert value < confidence.score(evidence(*ALL))[0] and "directory" in why[0]


def test_only_a_person_rejects_and_a_government_address_is_noted() -> None:
    assert confidence.level(evidence(*ALL), "rejected")[0] == "rejected"
    assert confidence.level(evidence(*ALL), "approved")[0] == "verified"
    _, why = confidence.level(evidence(*ALL, website="https://health.tn.gov.in/"), None)
    assert "government" in why[-1]


def test_the_same_address_is_a_duplicate_only_with_a_similar_name() -> None:
    address = "12 Anna Salai, Teynampet, Chennai 600018"
    index = dedupe.DedupeIndex()
    index.add(1, "Kaveri Hospital", "Chennai", None, None, None, address)

    def find(name, where=address, city=None):
        return index.find(name, city, None, None, None, where)

    assert find("Kaveri Hospital Teynampet").matched_on == "address"
    assert find("Palar Hospital") is None
    assert find("Kaveri Hospital Teynampet", where="Teynampet, Chennai") is None
    assert find("Kaveri Hospital Teynampet", where="98 Mount Road, Guindy, Chennai 600032") is None


async def test_a_website_that_cannot_be_opened_is_named_and_not_saved(general_run, session) -> None:
    search = FakeSearch(["https://kaverihospital.in/", "https://closedhospital.in/"])
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), search)
    assert [r.name for r in rows(session)] == ["Kaveri Hospital"]
    assert "Could not open" in run.alert and "closedhospital.in" in run.alert


async def test_results_filter_and_count_by_level_without_changing_records(general_run, session, engine, monkeypatch) -> None:
    other_number = FILLER.replace("2345 6789", "2345 1111")
    unsure = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=other_number)
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL, unsure), search)
    before = [(r.extra, r.state) for r in rows(session)]
    monkeypatch.setattr(app.state, "runner", Runner(web_settings(), engine=engine), raising=False)
    client = TestClient(app)
    every = client.get("/results", params={"mode": "web"}).json()
    only = client.get("/results", params={"mode": "web", "verification": "partial"}).json()
    assert every["verification_counts"] == {"verified": 1, "partial": 1, "unverified": 0, "rejected": 0}
    assert [r["company"] for r in only["items"]] == ["Palar Hospital"] and only["total"] == 1
    assert only["items"][0]["verification_reasons"]
    session.expire_all()
    assert [(r.extra, r.state) for r in rows(session)] == before


async def test_results_can_be_limited_to_one_search(general_run, session, engine, monkeypatch) -> None:
    await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    first = session.scalar(select(func.max(m.ResearchRun.id)))
    monkeypatch.setattr(app.state, "runner", Runner(web_settings(), engine=engine), raising=False)
    client = TestClient(app)
    assert client.get("/results", params={"mode": "web", "run": first}).json()["total"] == 1
    assert client.get("/results", params={"mode": "web", "run": first + 99}).json()["total"] == 0


async def test_each_organisation_is_read_then_checked_then_saved_and_the_run_ends_on_prepare(general_run, session, monkeypatch) -> None:
    events: list[str] = []
    record = web_pipeline._Organisations.step
    monkeypatch.setattr(web_pipeline._Organisations, "step", lambda self, name: (events.append(name), record(self, name)))

    class Web(FakeWeb):
        async def read_site(self, url):
            events.append("read")
            return await super().read_site(url)

    check, save = general.diagnose, web_pipeline._save
    monkeypatch.setattr(general, "diagnose", lambda *a: (events.append("check"), check(*a))[1])
    monkeypatch.setattr(web_pipeline, "_save", lambda *a: (events.append("save"), save(*a))[1])
    unsure = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="")
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    run = await general_run(SearchBrief(what="hospitals"), Web(HOSPITAL, unsure), search)
    # Discover and Verify now overlap: what is fixed is the order inside one organisation, and the end of the run.
    assert events[0] == "discover" and events[-2:] == ["dedupe", "prepare"]
    assert events.count("read") == events.count("save") == 2 and events.count("check") >= 2
    first_save = events.index("save")
    assert events.index("read") < events.index("check") < first_save
    assert events.index("dedupe") > first_save  # nothing is left to dedupe until the rows are saved
    assert run.stage == "prepare" and run.status == "completed"


async def test_a_failed_search_keeps_the_step_it_stopped_on(general_run, session, monkeypatch) -> None:
    def broken(*a):
        raise RuntimeError("boom")

    monkeypatch.setattr(general, "diagnose", broken)
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    assert run.status == "failed" and run.stage == "verify" and rows(session) == []


async def test_the_report_says_what_became_of_everything_found(general_run, session, engine, monkeypatch) -> None:
    other = org("palarhotel.in", "Palar Hotel", "We are a hotel with rooms.")
    urls = ["https://kaverihospital.in/", "https://palarhotel.in/", "https://closedhospital.in/"]
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL, other), FakeSearch(urls))
    monkeypatch.setattr(app.state, "runner", Runner(web_settings(), engine=engine), raising=False)
    client = TestClient(app)
    report = client.get(f"/runs/{run.id}/report").json()
    assert report["recorded"] is True
    by_site = {f["website"]: f for f in report["found"]}
    kaveri, hotel, closed = (by_site[u] for u in urls)
    assert (kaveri["website_status"], kaveri["outcome"], kaveri["name"]) == ("opened", "saved", "Kaveri Hospital")
    assert (hotel["website_status"], hotel["outcome"]) == ("opened", "not_confirmed")
    assert (closed["website_status"], closed["outcome"]) == ("failed", "not_confirmed")
    assert kaveri["company_id"] == rows(session)[0].id
    assert "2345" not in str(report)  # contacts stay with the saved records, never in the report

    await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(urls[:1]))
    again = client.get(f"/runs/{run.id + 1}/report").json()
    assert again["found"] == [] and again["known"][0]["name"] == "kaverihospital.in"
    assert client.get("/runs/999/report").status_code == 404


async def test_history_lists_every_search_and_totals_what_is_saved(general_run, session, engine, monkeypatch) -> None:
    first = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    again = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    monkeypatch.setattr(app.state, "runner", Runner(web_settings(), engine=engine), raising=False)
    history = TestClient(app).get("/history").json()
    assert [(s["id"], s["results"]) for s in history["searches"]] == [(again.id, 0), (first.id, 1)]
    totals = history["totals"]
    assert (totals["searches"], totals["organisations"]) == (2, 1)
    assert totals["verified"] + totals["partial"] + totals["unverified"] + totals["rejected"] == 1
    assert (totals["approved"], totals["sent"]) == (0, 0)
