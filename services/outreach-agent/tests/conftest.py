"""Fixtures: sqlite instead of MySQL, a template writer instead of a model, fakes instead of SMTP and Redis.

Nothing in these tests opens a network connection or sends an email.
"""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from app import models as m
from app.adapters import Delivery, OutgoingEmail
from app.adapters.handoff import HandoffClient
from app.config import Settings
from app.db import Base
from app.kit import spec
from app.services import drafting, emails, intake, origin, sending
from app.services.runner import Runner
from cargoflow_shared.agent_kit import AgentKit
from cargoflow_shared.db import utcnow
from cargoflow_shared.llm.providers import Completion, Usage
from cargoflow_shared.keystore import SecretBox
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

SETTINGS = Settings()  # every default: sending off (no provider connected), automation off


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


class FakeKit(AgentKit):
    """The real kit on sqlite, with the Redis publish replaced by a list."""

    def __init__(self, engine: Engine, publish_ok: bool = True) -> None:
        super().__init__(spec, Base, engine=engine, redis=None)
        self.published: list[Any] = []
        self.publish_ok = publish_ok

    async def _publish(self, event: Any) -> bool:
        if self.publish_ok:
            self.published.append(event)
        return self.publish_ok


@pytest.fixture
def kit(engine: Engine) -> FakeKit:
    return FakeKit(engine)


class RecordingMailer:
    """Stands in for SMTP. Records what would have been sent."""

    name = "smtp"

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    def send(self, email: OutgoingEmail) -> Delivery:
        self.sent.append(email)
        return Delivery("smtp", f"<{email.key}@test>", "250 OK")


def handoff_returning(rows: list[dict[str, Any]]) -> HandoffClient:
    return HandoffClient("http://handoff.test", httpx.MockTransport(lambda r: httpx.Response(200, json=rows)))


@pytest.fixture
def runner(engine: Engine, kit: FakeKit) -> Runner:
    return Runner(SETTINGS, engine=engine, kit=kit, writer=drafting.Writer(),
                  handoff_client=handoff_returning([]))  # fmt: skip


def prospect_in(**kw: Any) -> intake.ProspectIn:
    base = dict(prospect_id="T-1", company_name="Lotus Test Logistics", contact_name="Asha Verma",
                email="asha@lotustest.example", phone="+91 90000 11111", sector="Logistics", location="Pune",
                research_summary="Freight forwarder with 2 branches.")  # fmt: skip
    return intake.ProspectIn(**(base | kw))


def research_event(n: int = 1, **body: Any) -> dict[str, Any]:
    """A hand-off as the Research Agent publishes it after a person approved the row (tests only)."""
    lead = {"organisation": "Lotus Test Logistics", "organisation_type": "Logistics", "city": "Pune", "country": "IN",
            "website": "https://lotustest.example", "email": "asha@lotustest.example", "phone": "+91 90000 11111",
            "emails": [{"kind": "role", "value": "asha@lotustest.example", "evidence": {"source_url": "https://lotustest.example/contact"}}],
            "phones": [], "sources": [{"url": "https://lotustest.example/contact", "fetched_at": "2026-12-23T05:00:00Z"}],
            "verified": True, "run_id": 7, "approved_by": "owner", "approved_at": "2026-12-23T05:30:00",
            "company_id": n, "idempotency_key": f"research-lead:{n}", "correlation_id": f"c-{n}"} | body
    return {"handoff_id": f"h-{n}", "lead_id": f"R-{n}", "from": "research", "to": "outreach", "kind": "normal",
            "reason": "Approved research result", "payload": lead}


def origin_of(n: int = 1, **body: Any) -> dict[str, Any]:
    return origin.read(research_event(n, **body))[1]


def add_prospect(session: Session, **kw: Any) -> m.Prospect:
    n = 1 + (session.scalar(select(func.count()).select_from(m.Prospect)) or 0)
    kw.setdefault("research_company_id", n)
    kw["prospect_id"] = kw.get("prospect_id") or f"R-{n}"
    prospect, _ = intake.receive(session, prospect_in(**kw), origin=origin_of(n))
    session.commit()
    return prospect


def seed_leads(client: TestClient, *rows: dict[str, Any]) -> list[int]:
    """Leads as an approved Research hand-off creates them: through intake, each with its Research origin.

    There is no import, CSV or add-a-lead endpoint to use instead; the only way in is a Research event."""
    engine = client.app.state.runner.engine  # type: ignore[attr-defined]
    ids = []
    with Session(engine) as session:
        for row in rows:
            n = 1 + (session.scalar(select(func.count()).select_from(m.Prospect)) or 0)
            row = dict(row)
            run = {"run_id": row.pop("run_id")} if "run_id" in row else {}
            data = prospect_in(**({"prospect_id": f"R-{n}", "research_company_id": n} | row))
            prospect, _ = intake.receive(session, data, origin=origin_of(n, **run))
            session.commit()
            ids.append(prospect.id)
    return ids


def sending_on(client: TestClient) -> RecordingMailer:
    """Opens every real-sending lock on the app's runner and gives it a recording mailer (no connection is made)."""
    runner = client.app.state.runner  # type: ignore[attr-defined]
    runner.settings = replace(real(runner.settings), send_gap_min_seconds=0, send_gap_max_seconds=0)
    runner.mailer = RecordingMailer()
    return runner.mailer


def drafted(session: Session, **kw: Any) -> m.Email:
    prospect = add_prospect(session, **kw)
    email = emails.add_draft(
        session,
        prospect,
        drafting.Written(drafting.template_email(drafting.context_for(prospect, "initial", 1)), "template"),
    )
    session.commit()
    return email


def sent(
    engine: Engine, session: Session, days_ago: int = 0, settings: Settings | None = None, **kw: Any
) -> m.Prospect:
    """A prospect whose initial email went out (through the fake mailer) `days_ago` days ago."""
    settings = settings or real()
    # Real sending refuses reserved test domains (.example), so a sent lead uses a .co.in address.
    kw["email"] = (kw.get("email") or "asha@lotustest.co.in").replace(".example", ".co.in")
    email = drafted(session, **kw)
    emails.approve(session, email.id, "tester", settings)
    session.commit()
    assert (
        sending.send_one(engine, settings, RecordingMailer(), email.id, utcnow() - timedelta(days=days_ago))
        == 1
    )
    session.expire_all()
    return session.get_one(m.Prospect, email.prospect_id)


def real(settings: Settings = SETTINGS) -> Settings:
    """Settings with every real-sending lock open (used only with a fake mailer)."""
    return replace(settings, real_sending_enabled=True, smtp_host="smtp.test",
                   smtp_username="user", smtp_password="pw-not-real-123")  # fmt: skip


class FakeModel:
    """Stands in for OpenRouter in chat tests. It writes one plain summary line; the service decides the action."""

    name, model, is_mock = "openrouter", "fake/model", False

    def __init__(self) -> None:
        self.calls = 0

    async def ping(self) -> None:
        return None

    async def complete(self, *, system: str, messages: Any, schema: Any, max_tokens: int, **_: Any) -> Completion:
        self.calls += 1
        return Completion(schema(summary="Here is what I found.", cards=[]), Usage())


@pytest.fixture
def model(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    """The agent has an OpenRouter key (saved encrypted through the key endpoint) and a fake model behind it."""
    from app.kit import _OutreachFirst
    from app.kit import kit as app_kit

    fake = FakeModel()
    monkeypatch.setattr(app_kit, "box", SecretBox(Fernet.generate_key().decode()))
    monkeypatch.setattr(app_kit, "provider_factory", lambda provider, name, key, **kw: _OutreachFirst(fake))
    assert client.put("/agent/secret", json={"api_key": "sk-or-v1-" + "t" * 40}).status_code == 200
    return fake


@pytest.fixture
def chat(client: TestClient, model: FakeModel) -> Iterator[Any]:
    """Sends a message through the kit's chat endpoint (the agent has a key; a fake model writes the summary)."""
    from app import kit as k

    old = list(k._runner)
    k._runner[:] = [client.app.state.runner]  # type: ignore[attr-defined]
    sid = client.post("/chat/sessions", json={"title": "test"}).json()["id"]

    def say(text: str) -> dict[str, Any]:
        body = client.post(f"/chat/sessions/{sid}/messages", json={"content": text}).text
        events = {}
        for block in body.split("\n\n"):
            name = next((x[7:] for x in block.splitlines() if x.startswith("event: ")), None)
            data = next((x[6:] for x in block.splitlines() if x.startswith("data: ")), None)
            if name and data:
                events[name] = json.loads(data)
        return {"reply": events.get("result"), "action": events.get("action")}

    yield say
    k._runner[:] = old


@pytest.fixture
def client(engine: Engine, runner: Runner) -> Iterator[TestClient]:
    from app.kit import kit as app_kit
    from app.main import app

    old_runner, old_engine = app.state.runner, app_kit._engine
    app.state.runner, app_kit._engine = runner, engine
    with TestClient(app) as c:
        yield c
    app.state.runner, app_kit._engine = old_runner, old_engine
