"""Fixtures: sqlite instead of MySQL, a template writer instead of a model, fakes instead of SMTP and Redis.

Nothing in these tests opens a network connection or sends an email.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from app import models as m
from app.adapters import Delivery, OutgoingEmail
from app.adapters.handoff import HandoffClient
from app.adapters.research import ResearchClient
from app.config import Settings
from app.db import Base
from app.kit import spec
from app.services import drafting, emails, intake, sending
from app.services.runner import Runner
from cargoflow_shared.agent_kit import AgentKit
from cargoflow_shared.db import utcnow
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

SETTINGS = Settings()  # every default: simulation on, real sending off, automation off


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


def company(**contact: Any) -> dict[str, Any]:
    """A fictitious Research Agent company (GET /companies/{id})."""
    person = {"name": "Priya Raman", "role": "MD", "email": "priya@marinafreight.example", "phone": "+91 98400 12345",
              "email_verified": True, "source": "apollo"} | contact  # fmt: skip
    return {
        "id": 7,
        "name": "Marina Freight",
        "city": "Chennai",
        "domain": "marinafreight.example",
        "source": "web",
        "review_status": "approved",
        "enrichment": {
            "city": "Chennai",
            "branches": 3,
            "staff_size": 40,
            "business_type": "Forwarder",
            "website": "https://marinafreight.example",
        },
        "decision_makers": [person],
        "buying_signals": [{"kind": "hiring", "evidence": "Hiring two export executives"}],
    }


def research_returning(data: dict[str, Any] | None, status: int = 200) -> ResearchClient:
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=data))
    return ResearchClient("http://research.test", transport=transport)


def handoff_returning(rows: list[dict[str, Any]]) -> HandoffClient:
    return HandoffClient("http://handoff.test", httpx.MockTransport(lambda r: httpx.Response(200, json=rows)))


@pytest.fixture
def runner(engine: Engine, kit: FakeKit) -> Runner:
    return Runner(SETTINGS, engine=engine, kit=kit, research=research_returning(company()),
                  writer=drafting.Writer(), handoff_client=handoff_returning([]))  # fmt: skip


def prospect_in(**kw: Any) -> intake.ProspectIn:
    base = dict(prospect_id="T-1", company_name="Lotus Test Logistics", contact_name="Asha Verma",
                email="asha@lotustest.example", phone="+91 90000 11111", sector="Logistics", location="Pune",
                research_summary="Freight forwarder with 2 branches.")  # fmt: skip
    return intake.ProspectIn(**(base | kw))


def add_prospect(session: Session, **kw: Any) -> m.Prospect:
    prospect, _ = intake.receive(session, prospect_in(**kw))
    session.commit()
    return prospect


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
    engine: Engine, session: Session, days_ago: int = 0, settings: Settings = SETTINGS, **kw: Any
) -> m.Prospect:
    """A prospect whose initial email went out (simulated) `days_ago` days ago."""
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
    return replace(settings, simulation_mode=False, real_sending_enabled=True, smtp_host="smtp.test",
                   smtp_username="user", smtp_password="pw-not-real-123")  # fmt: skip


@pytest.fixture
def client(engine: Engine, runner: Runner) -> Iterator[TestClient]:
    from app.kit import kit as app_kit
    from app.main import app

    old_runner, old_engine = app.state.runner, app_kit._engine
    app.state.runner, app_kit._engine = runner, engine
    with TestClient(app) as c:
        yield c
    app.state.runner, app_kit._engine = old_runner, old_engine
