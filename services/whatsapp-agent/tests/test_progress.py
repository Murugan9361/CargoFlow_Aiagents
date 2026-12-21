"""The stage ticks on the dashboard are worked out from stored data."""
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from cargoflow_shared.db import utcnow

from app import models as m
from app.db import Base
from app.main import app


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(app.state, "engine", lambda: engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine) -> TestClient:
    return TestClient(app)


def add(client: TestClient, phone: str, consent: bool) -> None:
    body = {"phone": phone, "name": "Asha Test", "source": "ad_agent", "opted_in": consent}
    assert client.post("/leads", json=body).status_code == 200


def only(client: TestClient) -> dict:
    (row,) = client.get("/progress").json()
    assert row["created_at"]  # the dashboard counts new leads by this
    return row


def test_no_consent_stops_after_analysis(client: TestClient) -> None:
    add(client, "9000013001", consent=False)
    row = only(client)
    assert row["steps"] == ["done", "done", "todo", "todo", "todo", "todo"]
    assert (row["label"], row["destination"], row["sources"]) == ("No consent, not contacted", None, ["ad_agent"])


def test_greeted_lead_waits_for_reply(client: TestClient) -> None:
    add(client, "9000013002", consent=True)
    row = only(client)
    assert row["steps"] == ["done", "done", "done", "done", "now", "todo"]
    assert row["label"] == "Waiting for reply"


@pytest.mark.parametrize("text,destination", [("please call me", "calling"), ("what is the price?", "handoff")])
def test_passed_on(client: TestClient, engine: Engine, text: str, destination: str) -> None:
    add(client, "9000013003", consent=True)
    phone = only(client)["phone"]
    if destination == "calling":  # walk the scripted questions up to the call offer
        for answer in ("5", "yes", "this month", "yes"):
            client.post("/webhook/mock", json={"phone": phone, "text": answer})
    else:
        client.post("/webhook/mock", json={"phone": phone, "text": text})
    row = only(client)
    assert (row["destination"], row["steps"][4], row["steps"][5]) == (destination, "skipped", "now")

    with Session(engine) as s, s.begin():  # the worker has delivered it
        s.scalars(select(m.OutboxEvent)).one().published_at = utcnow()
    row = only(client)
    assert row["steps"][5] == "done" and row["label"].startswith("Sent to")
