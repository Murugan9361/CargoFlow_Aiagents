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
from app.services.runner import InvalidCity, NotConfigured, Runner


class OnRunner(Runner):
    async def is_enabled(self) -> bool:
        return True

    def _execute(self, run_id, city=None) -> None:
        self.executed = (run_id, city)


@pytest.fixture
def env(monkeypatch):
    for name in ("RESEARCH_ADAPTER_MODE", "SEARXNG_URL", "OPENROUTER_API_KEY", "OPENROUTER_MODEL",
                 "WEB_MAX_COMPANIES_PER_RUN", "WEB_DAILY_SEARCH_LIMIT", "WEB_DAILY_AI_LIMIT"):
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
    code = "import app.main, sys; print([x for x in ('app.adapters.apollo', 'app.adapters.vibe') if x in sys.modules])"
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == "[]"


def test_no_mock_code_is_left_in_the_service() -> None:
    root = Path(__file__).resolve().parents[1] / "app"
    assert not (root / "adapters" / "mock.py").exists()
    assert not hasattr(pipeline, "make_adapters") and not hasattr(pipeline, "execute_run")


def test_api_keys_do_not_appear_when_settings_are_printed() -> None:
    text = repr(web_settings(openrouter_api_key="SECRET-TWO"))
    assert "SECRET" not in text


def test_default_limits(env) -> None:
    web = WebSettings.from_env()
    assert (web.max_companies_per_run, web.daily_search_limit, web.daily_ai_limit) == (10, 40, 40)


@pytest.mark.parametrize("missing,name", [("searxng_url", "SEARXNG_URL"), ("openrouter_api_key", "OPENROUTER_API_KEY"), ("openrouter_model", "OPENROUTER_MODEL")])
async def test_a_missing_key_refuses_the_run_and_records_nothing(engine, session, missing, name) -> None:
    runner = OnRunner(web_settings(**{missing: ""}), engine=engine)
    with pytest.raises(NotConfigured, match=name):
        await runner.start("manual", city="Chennai")
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


async def test_a_paid_model_refuses_the_run_and_records_nothing(engine, session) -> None:
    runner = OnRunner(web_settings(openrouter_model="openai/gpt-4o-mini"), engine=engine)
    with pytest.raises(NotConfigured, match="paid models are not allowed"):
        await runner.start("manual", city="Chennai")
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


@pytest.mark.parametrize("city", [None, "", "Atlantis"])
async def test_a_real_run_needs_a_supported_city(engine, session, city) -> None:
    with pytest.raises(InvalidCity):
        await OnRunner(web_settings(), engine=engine).start("manual", city=city)
    assert session.scalar(select(func.count(m.ResearchRun.id))) == 0


async def test_a_real_run_starts_with_the_canonical_city(engine) -> None:
    import asyncio

    runner = OnRunner(web_settings(), engine=engine)
    run = await runner.start("manual", city="bangalore")
    await asyncio.gather(*runner._tasks)
    assert run.adapter_mode == "web" and runner.executed == (run.id, "Bengaluru")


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
    assert client(web_settings()).get("/credits").json() == [
        {"provider": "searxng", "used": 0, "budget": 40}, {"provider": "openrouter", "used": 0, "budget": 40}
    ]


def test_mode_endpoint_reports_web(client) -> None:
    assert client(web_settings()).get("/mode").json()["mode"] == "web"


def test_mode_endpoint_names_missing_settings_without_revealing_values(client) -> None:
    response = client(web_settings(searxng_url="", openrouter_api_key="SECRET-VALUE")).get("/mode")
    assert response.json() == {"sources": ["Organisation websites"], "mode": "web", "missing": ["SEARXNG_URL"], "api_configured": False}
    assert "SECRET" not in response.text


def test_recent_rows_carry_evidence_for_real_companies_only(client) -> None:
    api = client(web_settings())
    assert api.get("/recent", params=RANGE).json()[0]["evidence"]["fields"]["company_name"]["status"] == "verified"


def test_cities_endpoint(client) -> None:
    assert {"Chennai", "Delhi", "Kolkata"} <= set(client(web_settings()).get("/cities").json())


def test_api_explains_a_missing_key(client) -> None:
    response = client(web_settings(openrouter_api_key="")).post("/runs", json={"city": "Chennai"})
    assert response.status_code == 409 and "OPENROUTER_API_KEY" in response.json()["detail"]


def test_api_rejects_an_unknown_city(client) -> None:
    assert client(web_settings()).post("/runs", json={"city": "Atlantis"}).status_code == 422
