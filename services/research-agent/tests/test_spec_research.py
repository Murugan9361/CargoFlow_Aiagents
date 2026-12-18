"""Spec tests R6 and R7 (the rest of R1 to R5 are covered by the existing named tests, see spec map)."""

import pytest
from conftest import make_settings  # noqa: F401
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_pipeline import OneCompany, run_once

from app import models as m
from app.main import app
from app.services.runner import Runner


async def test_R6_each_contact_stores_its_source_and_date(engine, session, redis, prefix, icp) -> None:
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    contacts = session.scalars(select(m.DecisionMaker)).all()
    assert contacts
    assert all(c.source and c.sourced_on for c in contacts)


async def test_R7_stats_match_the_page_found_equals_the_parts_and_types_add_up(
    engine, session, redis, prefix, icp
) -> None:
    await run_once(engine, session, redis, prefix, icp)
    original = app.state.runner
    app.state.runner = Runner(make_settings(), engine=engine)
    try:
        client = TestClient(app)
        stats = client.get("/stats").json()
        types = client.get("/by-business-type").json()
    finally:
        app.state.runner = original
    by_status = dict(session.execute(select(m.ResearchResult.status, func.count()).group_by(m.ResearchResult.status)).all())
    assert stats["companies_found"] == sum(by_status.values())
    assert stats["companies_found"] == stats["leads_enriched"] + sum(v for k, v in by_status.items() if k != "Enriched")
    assert stats["duplicates_removed"] == by_status.get("Duplicate", 0)
    assert sum(t["count"] for t in types) <= stats["leads_enriched"]
    assert sum(t["count"] for t in types) == by_status["Enriched"]
