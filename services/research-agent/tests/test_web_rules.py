"""Real search with no AI: the rules, the city-address check, and a whole run from HTML to database."""
import httpx
import pytest
from sqlalchemy import select
from test_web_pipeline import FakeSearch, FakeWeb, rows, run_web, statuses  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import cities
from app import models as m
from app.adapters.web.fetch import Page, SafeFetcher, Site
from app.adapters.web.rules import RulesExtractor
from app.adapters.web.search import SearXNGSearch
from app.config import WebSettings
from app.services import verify

FILLER = (
    "Our team handles export and import documentation, packing and delivery for manufacturers and traders, "
    "and we answer every enquiry on the same working day. Call +91 44 2345 6789."
)
OFFICE = "Registered office: 12 Rajaji Salai, Chennai 600001."


def page(domain, name, description, office=OFFICE):
    return Site(domain, (Page(f"https://{domain}/", "\n".join((name, description, FILLER, office))),))


async def saved(site, city="Chennai"):
    if verify.precheck(site):
        return None
    company = verify.check(site, await RulesExtractor().extract(site), city)
    return company if company and company.status() == verify.ENRICHED else None


@pytest.mark.parametrize("domain,name,description,kind", [
    ("kaverifreight.in", "Kaveri Freight Private Limited", "We are an international freight forwarding company.", "Forwarder"),
    ("palarclearing.in", "Palar Clearing Private Limited", "We are a licensed customs house agent.", "CHA"),
    ("palarclearing.in", "Palar Clearing Pvt. Ltd.", "We are a CHA working at Chennai port and airport.", "CHA"),
    ("vaigailines.com", "Vaigai Lines Private Limited", "We are an NVOCC operating LCL services.", "NVOCC"),
    ("noyyalsupply.in", "Noyyal Supply LLP", "We provide third party logistics and warehousing.", "3PL"),
    ("noyyalsupply.in", "NOYYAL SUPPLY PVT LTD", "Noyyal is a 3PL provider for retail brands.", "3PL"),
    ("srmlogistics.in", "Sri Ranga Marine Logistics Private Limited", "We offer freight forwarding by sea and air.", "Forwarder"),
])
async def test_companies_that_should_be_found(domain, name, description, kind) -> None:
    company = await saved(page(domain, name, description))
    assert company is not None and company.business_type == kind and company.type_verified


@pytest.mark.parametrize("domain,name,description,office", [
    ("arabianfreight.in", "Arabian Freight Private Limited", "We are a freight forwarding company with shipments through Chennai port.", "Office: Andheri, Mumbai 400069."),
    ("coromandelacademy.in", "Coromandel Academy Private Limited", "We teach freight forwarding courses.", OFFICE),
    ("siruvani.in", "Siruvani Skills Private Limited", "We are a training institute for freight forwarding.", OFFICE),
    ("cloudship.in", "Cloudship Private Limited", "We build software for freight forwarding companies.", OFFICE),
    ("cloudshiptech.in", "Cloudship Technologies Private Limited", "We are a freight forwarding company.", OFFICE),
    ("madrastradeforum.in", "Madras Trade Forum", "Our members include Kaveri Freight Private Limited. We are an association of firms in freight forwarding.", OFFICE),
    ("moyarexports.in", "Moyar Exports Private Limited", "We are exporters. Kaveri Freight Private Limited is a freight forwarding company we use.", OFFICE),
    ("gundarpack.in", "Gundar Packaging Private Limited", "We are a supplier of cartons for freight forwarding companies.", OFFICE),
    ("vellarmovers.in", "Vellar Movers Private Limited", "We are not a freight forwarder.", OFFICE),
    ("bhavanicargo.in", "Bhavani Cargo Private Limited", "Moving your boxes across oceans since 1998.", OFFICE),
    ("kollidam.in", "Kollidam Freight", "We are a freight forwarding company.", OFFICE),
], ids=["mumbai-ships-to-chennai", "academy", "training-institute", "software", "tech-company-name", "association",
        "someone-elses-name", "supplier-to-forwarders", "denies-it", "informal-wording", "no-registered-name"])
async def test_companies_that_should_be_skipped(domain, name, description, office) -> None:
    assert await saved(page(domain, name, description, office)) is None


async def test_no_phone_or_business_email_means_not_saved() -> None:
    text = "Kaveri Freight Private Limited\nWe are a freight forwarding company.\n" + "We move cargo by sea and air for traders. " * 6 + "\n" + OFFICE
    assert await saved(Site("kaverifreight.in", (Page("https://kaverifreight.in/", text),))) is None


@pytest.mark.parametrize("raw", [
    "Welcome to Kaveri Freight Private Limited", "Copyright 2026 Kaveri Freight Private Limited",
    "Since 1998 we have been trusted. Kaveri Freight Private Limited", "About Us\nKaveri Freight Private Limited",
])
def test_the_name_is_read_without_the_words_around_it(raw) -> None:
    from app.adapters.web.rules import company_name

    assert company_name(Site("kaverifreight.in", (Page("https://kaverifreight.in/", raw),))) == "Kaveri Freight Private Limited"


# --- a city counts only as part of an address ---


@pytest.mark.parametrize("text", [
    "12 Rajaji Salai, Chennai 600001", "Chennai - 600 001", "Guindy, CHENNAI-600032.", "Chennai, Tamil Nadu 600017, India",
    "Chennai, Tamil Nadu, India - 600017", "Madras 600002", "PIN 600001, Chennai", "Chennai\nTamil Nadu\nPincode: 600040",
])
def test_a_chennai_address_is_recognised(text) -> None:
    assert cities.address_in(text, "Chennai")


@pytest.mark.parametrize("text", [
    "We ship through Chennai port", "Offices in Mumbai, Chennai and Kochi", "Andheri, Mumbai 400069. We also serve Chennai.",
    "Chennai 400069", "Chennai to Singapore, quote ref 600123", "Chennai 60000123", "Call Chennai on 044 600123", "",
])
def test_the_word_chennai_alone_is_not_an_address(text) -> None:
    assert cities.address_in(text, "Chennai") is None


@pytest.mark.parametrize("city", sorted(cities.load()))
def test_every_supported_city_can_be_verified_by_address(city) -> None:
    for prefix in cities.pins()[city]:
        assert cities.address_in(f"Office: 4 Station Road, {city} {prefix}005", city) == city
    assert cities.address_in(f"We deliver to {city} every day", city) is None


def test_navi_mumbai_is_not_mumbai() -> None:
    assert cities.address_in("Vashi, Navi Mumbai 400703", "Mumbai") is None
    assert cities.address_in("Vashi, Navi Mumbai 400703", "Nhava Sheva") == "Navi Mumbai"


def test_the_city_fix_applies_to_the_openrouter_path_too() -> None:
    from web_helpers import claim

    text = "Kaveri Freight Forwarders. We are a freight forwarding company shipping through Chennai port. Office: Andheri, Mumbai 400069."
    company = verify.check(Site("kaverifreight.in", (Page("https://kaverifreight.in/", text),)), claim(), "Chennai")
    assert company.city_source is None and company.status() == verify.NEEDS_REVIEW


# --- configuration ---


@pytest.fixture
def env(monkeypatch):
    for name in ("WEB_EXTRACTOR", "WEB_MAX_SITES_PER_RUN", "SEARXNG_URL", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")
    return monkeypatch


def test_no_key_is_needed_by_default(env) -> None:
    web = WebSettings.from_env()
    assert web.extractor == "rules" and web.missing() == []
    assert web.per_run_limits() == {"searxng": 20, "osm": 4, "wikidata": 4}  # 10 searches and 10 contact searches
    assert web.daily_limits() == {"searxng": 40, "osm": 100, "wikidata": 200}


def test_a_leftover_openrouter_setting_is_irrelevant(env) -> None:
    env.setenv("OPENROUTER_MODEL", "openai/gpt-4o-mini")
    assert WebSettings.from_env().missing() == []


def test_openrouter_still_needs_its_key_if_chosen(env) -> None:
    env.setenv("WEB_EXTRACTOR", "openrouter")
    assert WebSettings.from_env().missing() == ["OPENROUTER_API_KEY", "OPENROUTER_MODEL"]


def test_a_misspelled_extractor_is_refused(env) -> None:
    env.setenv("WEB_EXTRACTOR", "gpt")
    with pytest.raises(ValueError, match="WEB_EXTRACTOR"):
        WebSettings.from_env()


def test_the_runner_builds_no_openrouter_client(monkeypatch, engine) -> None:
    import asyncio

    from app.services import runner as runner_module
    from app.services import web_pipeline

    used = []

    async def fake_run(engine, run_id, settings, city, redis, search, fetcher, extractor, prefix, **_):
        used.append(type(extractor))

    def forbidden(*args, **kwargs):
        raise AssertionError("OpenRouter client was created")

    monkeypatch.setattr(web_pipeline, "execute_web_run", fake_run)
    monkeypatch.setattr(runner_module, "OpenRouterExtractor", forbidden)
    asyncio.run(runner_module.Runner(web_settings(extractor="rules"), engine=engine)._execute_web(1, "Chennai", None))
    assert used == [RulesExtractor]


# --- whole runs ---


async def test_a_run_stops_at_its_website_limit(run_web) -> None:
    web = FakeWeb()
    run = await run_web(FakeSearch([f"https://site{i}.in/" for i in range(30)]), web, RulesExtractor(), extractor="rules", max_sites_per_run=5)
    assert len(web.visited) == 5 and run.status == "budget_stopped" and "5 websites" in run.alert


HTML = """<html><head><title>Home</title><script>var x = "Fake Scripted Private Limited"</script></head><body>
<nav><ul><li>Home</li><li>Services</li><li>Contact</li></ul></nav>
<h1>Kaveri Freight Private Limited</h1>
<p>We are an <strong>international freight forwarding</strong> company serving exporters since 1998.</p>
<p>Our team handles sea and air cargo, documentation, packing and delivery for manufacturers and traders, and answers every enquiry the same day.</p>
<footer><address>12 Rajaji Salai,<br>Chennai - 600 001</address>
<a href="tel:+914423456789">Call</a> <a href="mailto:info@kaverifreight.in">Write</a></footer>
</body></html>"""


async def test_from_search_result_to_saved_company_with_no_ai(run_web, session) -> None:
    def website(request):
        if request.url.path == "/":
            return httpx.Response(200, headers={"content-type": "text/html"}, text=HTML)
        return httpx.Response(404)

    async def resolver(host):
        return ["93.184.216.34"]

    def searxng(request):
        return httpx.Response(200, json={"results": [{"url": "https://kaverifreight.in/"}], "unresponsive_engines": []})

    search = SearXNGSearch("http://searxng.test", httpx.AsyncClient(transport=httpx.MockTransport(searxng)))
    fetcher = SafeFetcher(resolver=resolver, transport=httpx.MockTransport(website))
    run = await run_web(search, fetcher, RulesExtractor(), extractor="rules")

    assert (run.status, run.alert) == ("completed", None)
    (company,) = rows(session)
    assert (company.name, company.city, company.domain, company.source) == ("Kaveri Freight Private Limited", "Chennai", "kaverifreight.in", "web")
    assert statuses(session) == ["Enriched"]
    fields = company.extra["fields"]
    assert fields["business_type"]["value"] == "Forwarder"
    assert fields["business_type"]["quote"] == "We are an international freight forwarding company serving exporters since 1998."
    assert fields["email"]["value"] == "info@kaverifreight.in" and fields["phone"]["value"] == "+914423456789"
    assert session.scalars(select(m.CreditUsage.provider).distinct()).all() == ["searxng"]
