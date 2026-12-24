"""Agent kit wiring for the outreach-agent: its own tables, a chat that needs a key (no mock mode), and Tamil text in MySQL."""

import os

import pytest
from app.db import Base
from app.kit import kit
from app.main import app
from cargoflow_shared.db import make_engine
from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine, inspect, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

KIT_TABLES = {
    "agent_settings",
    "agent_secrets",
    "agent_context_versions",
    "chat_sessions",
    "chat_messages",
    "handoff_log",
    "inbox_items",
    "llm_usage",
    "audit_log",
}
TAMIL = "முருகன் சரக்கு போக்குவரத்து & கப்பல் சேவை"


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def test_kit_tables_are_part_of_this_services_own_metadata() -> None:
    assert KIT_TABLES <= set(Base.metadata.tables)


def test_chat_without_a_key_says_so_and_makes_nothing_up(client: TestClient) -> None:
    sid = client.post("/chat/sessions", json={"title": "test", "lead_id": "L1"}).json()["id"]
    body = client.post(f"/chat/sessions/{sid}/messages", json={"content": TAMIL}).text
    assert "event: error" in body and "No API key is set for the Outreach Agent" in body
    assert '"mock"' not in body and "event: token" not in body  # no fake answer, no demo mode
    messages = client.get(f"/chat/sessions/{sid}").json()["messages"]
    assert not [m for m in messages if m["role"] == "assistant"]  # nothing is made up in its place


def test_settings_say_no_key_until_one_is_entered(client: TestClient) -> None:
    s = client.get("/agent/settings").json()
    assert s["agent"] == "outreach" and s["llm_mode"] == "no_key" and s["use_shared_key"] is False
    assert s["provider"] == "openrouter" and list(s["providers"]) == ["openrouter"]
    assert s["llm_mode_note"].startswith("No API key is set for the Outreach Agent")


def test_existing_routes_still_work(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"


@pytest.fixture
def mysql():
    password = os.environ.get("CF_OUTREACH_DB_PASSWORD")
    if not password:
        pytest.skip("CF_OUTREACH_DB_PASSWORD is not set; run through scripts/test.py")
    engine = make_engine(
        URL.create(
            "mysql+pymysql",
            username="cf_outreach",
            password=password,
            host="127.0.0.1",
            port=int(os.environ.get("MYSQL_HOST_PORT", "3308")),
            database="cargoflow_outreach",
            query={"charset": "utf8mb4"},
        )
    )
    yield engine
    engine.dispose()


def test_migration_created_the_kit_tables_in_mysql(mysql) -> None:
    assert KIT_TABLES <= set(inspect(mysql).get_table_names())


def test_tamil_chat_text_is_saved_and_read_back_in_mysql(mysql) -> None:
    m = kit.m
    with mysql.connect() as conn:
        transaction = conn.begin()
        try:
            with Session(conn, join_transaction_mode="create_savepoint") as session:
                session.add(m.ChatSession(id="tamil-test", title=TAMIL))
                session.flush()
                session.add(
                    m.ChatMessage(
                        session_id="tamil-test", role="user", content=TAMIL, result={"summary": TAMIL}
                    )
                )
                session.flush()
                session.expire_all()
                row = session.query(m.ChatMessage).filter_by(session_id="tamil-test").one()
                assert row.content == TAMIL and row.result == {"summary": TAMIL}
                assert session.get(m.ChatSession, "tamil-test").title == TAMIL
                sql = (
                    "select table_collation from information_schema.tables "
                    "where table_name='chat_messages' and table_schema=database()"
                )
                collation = conn.execute(text(sql)).scalar()
                assert collation == "utf8mb4_unicode_ci"
        finally:
            transaction.rollback()
