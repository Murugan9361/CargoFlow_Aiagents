"""Free-tier request limits, the Chennai-only start, and which companies are in scope."""
from datetime import timedelta

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb, run_web  # noqa: F401
from web_helpers import FILLER, claim, no_network, site, web_settings  # noqa: F401

from cargoflow_shared.db import utcnow

from app import models as m
from app.adapters.web.fetch import Page, Site
from app.config import WebSettings
from app.main import app
from app.services import verify
from app.services.runner import InvalidCity, Runner


def rejected_sites(count):
    """Real-looking websites that all fail verification: the case that uses the most requests, because nothing is ever saved."""
    sites = [site(f"company{i}.in") for i in range(count)]
    search = FakeSearch([f"https://company{i}.in/" for i in range(count)])
    return search, FakeWeb(*sites), FakeAI(claim(is_logistics_company=False))


def calls(session, provider):
    return session.scalar(select(func.count(m.CreditUsage.id)).where(m.CreditUsage.provider == provider))


# --- per run ---


async def test_one_run_cannot_make_more_than_20_ai_calls_by_default(run_web, session) -> None:
    search, web, ai = rejected_sites(200)
    run = await run_web(search, web, ai)
    assert ai.calls == 20 == calls(session, "openrouter")
    assert run.status == "budget_stopped" and "20 requests in one run" in run.alert


async def test_the_per_run_ai_limit_is_configurable(run_web) -> None:
    search, web, ai = rejected_sites(50)
    await run_web(search, web, ai, max_ai_calls_per_run=7)
    assert ai.calls == 7


async def test_the_per_run_search_limit(run_web) -> None:
    search = FakeSearch()
    run = await run_web(search, FakeWeb(), FakeAI(), max_searches_per_run=3)
    assert search.calls == 3 and run.status == "completed"


async def test_a_new_run_gets_a_new_per_run_allowance(run_web) -> None:
    for _ in range(2):
        search, web, ai = rejected_sites(50)
        await run_web(search, web, ai, max_ai_calls_per_run=4)
        assert ai.calls == 4


# --- per day ---


async def test_the_daily_ai_limit_holds_across_runs(run_web, session) -> None:
    total = 0
    for _ in range(4):
        search, web, ai = rejected_sites(50)
        run = await run_web(search, web, ai)
        total += ai.calls
    assert total == 40 == calls(session, "openrouter")
    assert run.status == "budget_stopped" and "40 requests a day" in run.alert


async def test_nothing_at_all_is_called_once_the_days_searches_are_used_up(run_web, session) -> None:
    for _ in range(40):
        session.add(m.CreditUsage(run_id=1, provider="searxng", operation="search", credits=1, is_mock=False))
    session.commit()
    search, web, ai = rejected_sites(5)
    run = await run_web(search, web, ai)
    assert run.status == "budget_stopped" and search.calls == 0 and ai.calls == 0


async def test_yesterdays_requests_do_not_count_today(run_web, session) -> None:
    yesterday = utcnow() - timedelta(days=1, hours=1)
    session.add(m.CreditUsage(run_id=1, provider="openrouter", operation="x", credits=1000, is_mock=False, created_at=yesterday))
    session.commit()
    ai = FakeAI()
    await run_web(FakeSearch(["https://kaverifreight.in/"]), FakeWeb(site(emails=["info@kaverifreight.in"])), ai)
    assert ai.calls == 1


async def test_mock_credits_do_not_count(run_web, session) -> None:
    session.add(m.CreditUsage(run_id=1, provider="openrouter", operation="x", credits=100_000, is_mock=True))
    session.commit()
    ai = FakeAI()
    await run_web(FakeSearch(["https://kaverifreight.in/"]), FakeWeb(site(emails=["info@kaverifreight.in"])), ai)
    assert ai.calls == 1


# --- configuration ---


@pytest.fixture
def env(monkeypatch):
    for name in ("WEB_MAX_SEARCHES_PER_RUN", "WEB_MAX_AI_CALLS_PER_RUN", "WEB_DAILY_SEARCH_LIMIT", "WEB_DAILY_AI_LIMIT", "WEB_ALLOWED_CITIES"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_safe_defaults(env) -> None:
    web = WebSettings.from_env()
    assert (web.max_searches_per_run, web.max_ai_calls_per_run) == (10, 20)
    assert (web.daily_search_limit, web.daily_ai_limit) == (40, 40)
    assert web.allowed_cities == ("Chennai",)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "lots"])
@pytest.mark.parametrize("name", ["WEB_DAILY_SEARCH_LIMIT", "WEB_DAILY_AI_LIMIT"])
def test_a_nonsense_limit_is_refused(env, name, value) -> None:
    env.setenv(name, value)
    with pytest.raises(ValueError):
        WebSettings.from_env()


def test_cities_can_be_opened_up_later(env) -> None:
    env.setenv("WEB_ALLOWED_CITIES", "Chennai, bangalore")
    assert WebSettings.from_env().allowed_cities == ("Chennai", "Bengaluru")
    env.setenv("WEB_ALLOWED_CITIES", "all")
    assert WebSettings.from_env().allowed_cities == ()


def test_a_misspelled_city_is_refused(env) -> None:
    env.setenv("WEB_ALLOWED_CITIES", "Chenai")
    with pytest.raises(ValueError, match="Chenai"):
        WebSettings.from_env()


# --- Chennai only, to start ---


@pytest.mark.parametrize("city", ["Mumbai", "Kolkata", "Delhi"])
async def test_other_cities_are_refused_while_limited_to_chennai(engine, session, city) -> None:
    class On(Runner):
        async def is_enabled(self) -> bool:
            return True

    with pytest.raises(InvalidCity, match="limited to: Chennai"):
        await On(web_settings(allowed_cities=("Chennai",)), engine=engine).start("manual", city=city)
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


def test_the_city_picker_offers_only_allowed_cities(engine) -> None:
    original = app.state.runner
    app.state.runner = Runner(web_settings(allowed_cities=("Chennai",)), engine=engine)
    try:
        assert TestClient(app).get("/cities").json() == ["Chennai"]
    finally:
        app.state.runner = original


# --- which companies are in scope ---


@pytest.mark.parametrize("kind", ["Forwarder", "CHA", "NVOCC", "3PL"])
def test_the_four_target_types_are_accepted(kind) -> None:
    assert verify.check(site(), claim(business_type=kind), "Chennai") is not None


@pytest.mark.parametrize("kind", ["Courier", None])
def test_couriers_and_unclassified_companies_are_rejected(kind) -> None:
    assert verify.check(site(), claim(business_type=kind), "Chennai") is None


def test_a_company_with_no_sign_of_being_in_india_is_rejected() -> None:
    text = f"Kaveri Freight Forwarders. We are a freight forwarding company based in Rotterdam. {FILLER}"
    foreign = Site("kaverifreight.com", (Page("https://kaverifreight.com/", text),))
    assert verify.check(foreign, claim(), "Chennai") is None


def test_a_business_type_the_website_does_not_confirm_cannot_be_enriched() -> None:
    s = site(emails=["info@kaverifreight.in"])
    company = verify.check(s, claim(business_type="NVOCC", business_type_quote="We are a licensed NVOCC"), "Chennai")
    assert company.status() == "Needs review"


def test_the_searches_are_only_for_the_target_types() -> None:
    from app.services.web_pipeline import QUERIES

    assert not any("courier" in q.lower() for q in QUERIES)
