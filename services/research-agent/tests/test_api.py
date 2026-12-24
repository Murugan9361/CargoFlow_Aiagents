from datetime import datetime

import pytest
from conftest import make_settings, new_run
from fastapi.testclient import TestClient

from app import models as m
from app.main import app
from app.services.runner import Runner


@pytest.fixture
def client(engine, session) -> TestClient:
    run_id = new_run(session)
    rows = [  # found_at is UTC; 19:00 UTC on the 15th is already the 16th in India
        ("காவேரி கப்பல் சேவை", "Chennai", datetime(2026, 12, 15, 19, 0), "Enriched", "NVOCC"),
        ("Coastal Couriers", "Chennai", datetime(2026, 12, 16, 5, 0), "Enriched", "Courier"),
        ("Harbour Clearing", "Mumbai", datetime(2026, 12, 16, 6, 0), "No phone found", "CHA"),
        ("Coastal Couriers", "Chennai", datetime(2026, 12, 17, 5, 0), "Duplicate", None),
    ]
    for i, (name, city, at, status, kind) in enumerate(rows, start=1):
        session.add(m.CompanyFound(id=i, run_id=run_id, source="apollo", external_id=str(i), name=name, city=city, found_at=at))
        session.flush()
        if kind:
            session.add(m.CompanyEnrichment(company_id=i, business_type=kind))
        session.add(m.ResearchResult(company_id=i, run_id=run_id, status=status))
    session.commit()
    original = app.state.runner
    app.state.runner = Runner(make_settings(), engine=engine)
    yield TestClient(app)
    app.state.runner = original


RANGE = {"from": "2026-12-16", "to": "2026-12-17"}


def test_stats(client) -> None:
    assert client.get("/stats", params=RANGE).json() == {
        "companies_found": 4, "leads_enriched": 2, "verified_contacts": 2, "duplicates_removed": 1
    }


def test_city_filter(client) -> None:
    assert client.get("/stats", params={**RANGE, "city": "Mumbai"}).json()["companies_found"] == 1


def test_days_are_indian_days(client) -> None:
    assert client.get("/companies-per-day", params=RANGE).json() == [
        {"date": "2026-12-16", "count": 3}, {"date": "2026-12-17", "count": 1}
    ]


def test_by_business_type_counts_enriched_leads_and_includes_courier(client) -> None:
    rows = client.get("/by-business-type", params=RANGE).json()
    # Only the kinds that were found: no fixed list of industries fills the chart with zeros.
    assert {r["business_type"]: r["count"] for r in rows} == {"NVOCC": 1, "Courier": 1}


def test_recent_is_newest_first_with_utc_timestamps(client) -> None:
    rows = client.get("/recent", params=RANGE).json()
    assert [r["id"] for r in rows] == [4, 3, 2, 1]
    assert rows[-1]["found_at"] == "2026-12-15T19:00:00Z"


def test_company_detail(client) -> None:
    body = client.get("/companies/1").json()
    assert body["name"] == "காவேரி கப்பல் சேவை" and body["result"] == "Enriched"
    assert client.get("/companies/9999").status_code == 404


def test_runs(client) -> None:
    assert client.get("/runs").json()[0]["trigger"] == "manual"


def test_credits(client) -> None:
    rows = client.get("/credits").json()
    assert rows and all(r["used"] == 0 and r["budget"] for r in rows)
    assert {r["provider"] for r in rows} >= {"searxng"} and not {"apollo", "vibe"} & {r["provider"] for r in rows}


def test_backwards_range_is_rejected(client) -> None:
    assert client.get("/stats", params={"from": "2026-12-17", "to": "2026-12-16"}).status_code == 422
