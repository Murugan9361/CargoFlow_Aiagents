"""Mode switching, API behaviour, and that Apollo is disconnected."""
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.config import Settings, WebSettings
from app.main import app
from app.services import pipeline
from app.brief import SearchBrief
from app.services.runner import InvalidPlace, NotConfigured, Runner

HOSPITALS = SearchBrief(what="hospitals")


class OnRunner(Runner):
    async def is_enabled(self) -> bool:
        return True

    def _execute(self, run_id, city=None, brief=None, resume=None) -> None:
        self.executed = (run_id, city)


@pytest.fixture
def env(monkeypatch):
    for name in ("RESEARCH_ADAPTER_MODE", "SEARXNG_URL", "WEB_DEFAULT_COUNT", "WEB_MAX_PER_RUN", "WEB_BATCH_SIZE",
                 "WEB_DAILY_SEARCH_LIMIT", "GEOCODER_URL", "RESEARCH_BLOCKED_COUNTRIES"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_real_search_is_the_default_and_only_mode(env) -> None:
    assert Settings.from_env().adapter_mode == "web"


@pytest.mark.parametrize("mode", ["mock", "live", "anything"])
def test_there_is_no_mock_mode(env, mode) -> None:
    env.setenv("RESEARCH_ADAPTER_MODE", mode)
    with pytest.raises(ValueError, match="only mode"):
        Settings.from_env()


def test_the_running_service_never_loads_apollo_or_vibe() -> None:
    root = Path(__file__).resolve().parents[1]
    assert not (root / "app" / "adapters" / "apollo.py").exists() and not (root / "app" / "adapters" / "vibe.py").exists()
    code = "import app.main, sys; print([x for x in sys.modules if x.startswith('app.adapters.') and x.split('.')[-1] in ('apollo', 'vibe')])"
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, cwd=root)
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip() == "[]"


def test_no_mock_code_is_left_in_the_service() -> None:
    root = Path(__file__).resolve().parents[1] / "app"
    assert not (root / "adapters" / "mock.py").exists()
    assert not hasattr(pipeline, "make_adapters") and not hasattr(pipeline, "execute_run")


def test_api_keys_do_not_appear_when_settings_are_printed() -> None:
    text = repr(web_settings(research_api_key="SECRET-TWO"))
    assert "SECRET" not in text


def test_default_limits(env) -> None:
    web = WebSettings.from_env()
    assert (web.default_count, web.max_per_run, web.batch_size, web.daily_search_limit) == (10, 200, 25, 1000)
    assert web.geocoder_url == "" and web.blocked_countries == ()


async def test_a_missing_setting_refuses_the_run_and_records_nothing(engine, session) -> None:
    runner = OnRunner(web_settings(searxng_url=""), engine=engine)
    with pytest.raises(NotConfigured, match="SEARXNG_URL"):
        await runner.start("manual", city="Lagos", brief=HOSPITALS)
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


@pytest.mark.parametrize("city", [None, "", "   "])
async def test_a_run_needs_somewhere_to_search(engine, session, city) -> None:
    with pytest.raises(InvalidPlace, match="where to search"):
        await OnRunner(web_settings(), engine=engine).start("manual", city=city, brief=HOSPITALS)
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


async def test_a_run_needs_something_to_look_for(engine, session) -> None:
    with pytest.raises(InvalidPlace, match="what kind"):
        await OnRunner(web_settings(), engine=engine).start("manual", city="Lagos")
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


@pytest.mark.parametrize("city", ["Coimbatore", "Lagos", "Berlin", "Sao Paulo", "Atlantis", "Ulaanbaatar", "São Paulo"])
async def test_a_run_starts_for_any_place_exactly_as_typed(engine, city) -> None:
    import asyncio

    runner = OnRunner(web_settings(), engine=engine)
    run = await runner.start("manual", city=city, brief=HOSPITALS)
    await asyncio.gather(*runner._tasks)
    assert run.adapter_mode == "web" and runner.executed == (run.id, city)
    assert run.query["city"] == city and run.query["what"] == "hospitals"


async def test_the_whole_world_needs_no_place(engine) -> None:
    runner = OnRunner(web_settings(), engine=engine)
    run = await runner.start("manual", brief=SearchBrief(what="universities", world=True, limit=20, ranking="top"))
    assert run.query == {"what": "universities", "world": True, "limit": 20, "ranking": "top", "city": None}


async def test_more_than_one_run_holds_is_cut_and_what_was_asked_is_kept(engine) -> None:
    runner = OnRunner(web_settings(), engine=engine)
    run = await runner.start("manual", city="Kenya", brief=SearchBrief(what="hospitals", limit=500))
    assert run.query["limit"] == 200 and run.query["asked"] == 500


async def test_the_weekly_schedule_never_starts_a_real_run(engine, session) -> None:
    runner = OnRunner(web_settings(), engine=engine)
    await runner.on_schedule(None)
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


@pytest.fixture
def client(engine, session):
    for i, (mode, source, name) in enumerate([("web", "web", "Kaveri Freight")], start=1):
        session.add(m.ResearchRun(id=i, trigger="manual", status="completed", adapter_mode=mode))
        session.flush()
        extra = {"fields": {"company_name": {"status": "verified"}}}
        session.add(m.CompanyFound(id=i, run_id=i, source=source, external_id=str(i), name=name, city="Chennai", found_at=datetime(2026, 12, 16, 6, 0), extra=extra))
        session.flush()
        session.add(m.ResearchResult(company_id=i, run_id=i, status="Enriched"))
    session.commit()
    original = app.state.runner

    def make(settings):
        app.state.runner = OnRunner(settings, engine=engine)
        return TestClient(app)

    yield make
    app.state.runner = original


RANGE = {"from": "2026-12-16", "to": "2026-12-17"}


RANGE = {"from": "2026-12-16", "to": "2026-12-17"}


def test_the_dashboard_shows_only_real_companies_and_runs(client) -> None:
    api = client(web_settings())
    assert [r["company"] for r in api.get("/recent", params=RANGE).json()] == ["Kaveri Freight"]
    assert api.get("/stats", params=RANGE).json()["companies_found"] == 1
    assert [r["id"] for r in api.get("/runs").json()] == [1]


def test_a_mock_mode_request_is_refused(client) -> None:
    assert client(web_settings()).get("/recent", params={**RANGE, "mode": "mock"}).status_code == 422


def test_company_detail_includes_evidence_for_real_companies_only(client) -> None:
    api = client(web_settings())
    assert api.get("/companies/1").json()["evidence"]["fields"]["company_name"]["status"] == "verified"


def test_credits_show_todays_free_requests_in_web_mode(client) -> None:
    assert client(web_settings()).get("/credits").json() == [{"provider": "searxng", "used": 0, "budget": 1000}]


def test_mode_endpoint_reports_web(client) -> None:
    assert client(web_settings()).get("/mode").json()["mode"] == "web"


def test_mode_endpoint_names_missing_settings_without_revealing_values(client) -> None:
    response = client(web_settings(searxng_url="", research_api_key="SECRET-VALUE")).get("/mode")
    assert response.json() == {"sources": ["Organisation websites"], "mode": "web", "missing": ["SEARXNG_URL"], "api_configured": False}
    assert "SECRET" not in response.text


def test_recent_rows_carry_evidence_for_real_companies_only(client) -> None:
    api = client(web_settings())
    assert api.get("/recent", params=RANGE).json()[0]["evidence"]["fields"]["company_name"]["status"] == "verified"


def test_there_is_no_list_of_places_to_choose_from(client) -> None:
    api = client(web_settings())
    assert api.get("/cities").status_code == 404
    countries = api.get("/countries").json()  # only for the setting that blocks sending, never for searching
    assert len(countries) > 200 and {"code": "NG", "name": "Nigeria"} in countries


def test_api_explains_a_missing_setting(client) -> None:
    response = client(web_settings(searxng_url="")).post("/runs", json={"what": "hospitals", "city": "Lagos"})
    assert response.status_code == 409 and "SEARXNG_URL" in response.json()["detail"]


@pytest.mark.parametrize("city", ["Atlantis", "Lagos", "Berlin", "Coimbatore"])
def test_api_accepts_any_place(client, city) -> None:
    response = client(web_settings()).post("/runs", json={"what": "hospitals", "city": city, "limit": 3})
    assert response.status_code == 202 and response.json()["query"]["city"] == city


def test_api_needs_to_know_what_to_look_for(client) -> None:
    response = client(web_settings()).post("/runs", json={"city": "Lagos"})
    assert response.status_code == 422 and "what kind" in response.json()["detail"]


def test_api_refuses_personal_data_requests(client) -> None:
    response = client(web_settings()).post("/runs", json={"what": "home address of Dr Anita Rao", "city": "Lagos"})
    assert response.status_code == 422 and "personal data" in response.json()["detail"]
