"""Runs against the MySQL container: isolation between users, and Tamil text."""
import os
from pathlib import Path
from collections.abc import Iterator
from itertools import permutations

import pytest
from sqlalchemy import URL, Column, Engine, Integer, MetaData, String, Table, insert, select, text
from sqlalchemy.exc import DBAPIError

from cargoflow_shared.db import COLLATION, TABLE_ARGS, make_engine

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = {"core": "gateway", "ads": "services/ad-agent"}


def latest_revision(name: str) -> str:
    """The newest migration on disk, so this test does not go stale with every new revision."""
    folder = ROOT / FOLDERS.get(name, f"services/{name}-agent") / "migrations" / "versions"
    return max(p.name.split("_")[0] for p in folder.glob("0*.py"))


DBS = ['core', 'research', 'ads', 'outreach', 'whatsapp', 'calling', 'qualifier', 'handoff', 'nurture', 'closing', 'analytics']
DENIED = {1044, 1142}  # database access denied / command denied on table


def engine_for(name: str) -> Engine:
    return make_engine(
        URL.create(
            "mysql+pymysql",
            username=f"cf_{name}",
            password=os.environ[f"CF_{name.upper()}_DB_PASSWORD"],
            host="127.0.0.1",
            port=int(os.environ.get("MYSQL_HOST_PORT", "3308")),
            database=f"cargoflow_{name}",
            query={"charset": "utf8mb4"},
        )
    )


@pytest.fixture(scope="module")
def engines() -> Iterator[dict[str, Engine]]:
    all_engines = {name: engine_for(name) for name in DBS}
    yield all_engines
    for engine in all_engines.values():
        engine.dispose()


@pytest.mark.parametrize("name", DBS)
def test_user_sees_only_its_own_database(engines: dict[str, Engine], name: str) -> None:
    with engines[name].connect() as conn:
        visible = set(conn.scalars(text("SHOW DATABASES"))) - {"information_schema", "performance_schema"}
    assert visible == {f"cargoflow_{name}"}


@pytest.mark.parametrize("statement", [
    "SELECT * FROM `{db}`.alembic_version",
    "INSERT INTO `{db}`.alembic_version VALUES ('intruder')",
    "CREATE TABLE `{db}`.intruder (id INT)",
], ids=["read", "write", "create"])
@pytest.mark.parametrize("user,target", list(permutations(DBS, 2)))
def test_user_is_denied_other_databases(
    engines: dict[str, Engine], user: str, target: str, statement: str
) -> None:
    with engines[user].connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            conn.execute(text(statement.format(db=f"cargoflow_{target}")))
    assert caught.value.orig.args[0] in DENIED


@pytest.mark.parametrize("name", DBS)
def test_database_default_collation(engines: dict[str, Engine], name: str) -> None:
    with engines[name].connect() as conn:
        row = conn.execute(text("SELECT @@character_set_database, @@collation_database")).one()
    assert tuple(row) == ("utf8mb4", COLLATION)


@pytest.mark.parametrize("name", DBS)
def test_migration_ran(engines: dict[str, Engine], name: str) -> None:
    with engines[name].connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == latest_revision(name)


@pytest.mark.parametrize("name", DBS)
def test_saves_and_reads_tamil_text(engines: dict[str, Engine], name: str) -> None:
    samples = [
        "சென்னை துறைமுகத்தில் சரக்கு பெட்டகம் தாமதம்",
        "Demurrage கட்டணம் எவ்வளவு?",
        "कंटेनर चेन्नई पहुंच गया",
    ]
    table = Table(
        "_utf8mb4_roundtrip", MetaData(),
        Column("id", Integer, primary_key=True), Column("body", String(255), nullable=False),
        **TABLE_ARGS,
    )
    engine = engines[name]
    table.drop(engine, checkfirst=True)
    table.create(engine)
    try:
        with engine.begin() as conn:
            conn.execute(insert(table), [{"body": s} for s in samples])
        with engine.connect() as conn:
            assert list(conn.scalars(select(table.c.body).order_by(table.c.id))) == samples
            info = conn.execute(text(
                "SELECT ENGINE, TABLE_COLLATION FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '_utf8mb4_roundtrip'"
            )).one()
            assert tuple(info) == ("InnoDB", COLLATION)
    finally:
        table.drop(engine)
