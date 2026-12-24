import os
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.config import Settings
from app.db import Base


@pytest.fixture(autouse=True)
def no_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A key in the developer's shell must never turn a test into a paid call."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_ENABLED", raising=False)


@pytest.fixture(autouse=True)
def model_is_available() -> Iterator[None]:
    """Basic mode is remembered in memory for a few minutes: one test must not leave the next one in it."""
    from app import modelstate

    modelstate.clear()
    yield
    modelstate.clear()


@pytest.fixture(autouse=True)
def approval_happens_here() -> Iterator[None]:
    """"Where approval happens" is kept in memory once loaded: one test must not leave the next one in "outreach"."""
    from app import approvalmode

    approvalmode.reset()
    yield
    approvalmode.reset()


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def prefix() -> str:
    return f"test-{uuid.uuid4().hex}"


@pytest.fixture
async def redis(prefix: str) -> AsyncIterator[Redis]:
    url = os.environ.get("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL is not set; run through scripts/test.py")
    client = Redis.from_url(url)
    yield client
    keys = [k async for k in client.scan_iter(f"{prefix}:*")]
    if keys:
        await client.delete(*keys)
    await client.aclose()


def make_settings(**budgets: int | None) -> Settings:
    return Settings(adapter_mode="web", redis_url=None, weekly_hour_ist=9, budgets={}, costs={})


class FakeModel:
    """A stand-in for the agent's own model in tests only. The running app never loads this."""

    name, model, is_mock = "anthropic", "claude-sonnet-5-5", False

    def __init__(self, reply: dict | None = None) -> None:
        self.reply = reply or {"summary": "ok", "suggested_next": "outreach"}

    async def complete(self, *, system, messages, schema, max_tokens):
        from cargoflow_shared.llm.providers import Completion, Usage

        return Completion(schema.model_validate(self.reply), Usage(1, 1))

    async def ping(self) -> None:
        return None


def new_run(session: Session) -> int:
    run = m.ResearchRun(trigger="manual", adapter_mode="web")
    session.add(run)
    session.commit()
    return run.id
