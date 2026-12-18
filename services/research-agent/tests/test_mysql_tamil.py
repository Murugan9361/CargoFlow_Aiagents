"""Against the real MySQL, in a transaction that is rolled back. Needs migration 0002 applied."""
import os

import pytest
from sqlalchemy import URL, select, text
from sqlalchemy.orm import Session

from cargoflow_shared.db import COLLATION, make_engine

from app import models as m

NAME = "முருகன் சரக்கு போக்குவரத்து & கப்பல் சேவை"
TABLES = {
    "research_runs", "companies_found", "company_enrichment", "decision_makers",
    "buying_signals", "duplicate_matches", "credit_usage", "research_results",
}


@pytest.fixture
def mysql():
    password = os.environ.get("CF_RESEARCH_DB_PASSWORD")
    if not password:
        pytest.skip("CF_RESEARCH_DB_PASSWORD is not set; run through scripts/test.py")
    engine = make_engine(
        URL.create(
            "mysql+pymysql", username="cf_research", password=password, host="127.0.0.1",
            port=int(os.environ.get("MYSQL_HOST_PORT", "3308")), database="cargoflow_research",
            query={"charset": "utf8mb4"},
        )
    )
    yield engine
    engine.dispose()


def test_tamil_company_name_is_saved_and_read_back(mysql) -> None:
    with mysql.connect() as conn:
        transaction = conn.begin()
        try:
            with Session(conn, join_transaction_mode="create_savepoint") as session:
                run = m.ResearchRun(trigger="test", status="completed", adapter_mode="mock")
                session.add(run)
                session.flush()
                company = m.CompanyFound(run_id=run.id, source="test", external_id="tamil", name=NAME, city="Chennai")
                session.add(company)
                session.flush()
                company_id = company.id
                session.expunge_all()
                assert session.scalar(select(m.CompanyFound.name).where(m.CompanyFound.id == company_id)) == NAME
        finally:
            transaction.rollback()


def test_the_eight_tables_exist_in_utf8mb4(mysql) -> None:
    with mysql.connect() as conn:
        rows = dict(conn.execute(text(
            "SELECT TABLE_NAME, TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()"
        )).all())
    # The agent kit adds its own tables to this database, so the eight research tables must be there, not alone.
    assert TABLES <= set(rows)
    assert {c for t, c in rows.items() if t != "alembic_version"} == {COLLATION}
