"""The two endpoints the Ad and Outreach agents call."""
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.db import Base
from app.main import app
from app.services import brain, conversations

AD = "/api/v1/leads/from-ad-agent"
OUTREACH = "/api/v1/leads/from-outreach-agent"
AD_KEY, OUT_KEY = {"X-Agent-Key": "ad-test-key"}, {"X-Agent-Key": "outreach-test-key"}


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(app.state, "engine", lambda: engine)
    monkeypatch.setenv("AD_AGENT_API_KEY", AD_KEY["X-Agent-Key"])
    monkeypatch.setenv("OUTREACH_AGENT_API_KEY", OUT_KEY["X-Agent-Key"])
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine) -> TestClient:
    return TestClient(app)


def ad(**changes) -> dict:
    return {"lead_id": "AD-1", "customer_name": "Asha Test", "phone_number": "90000 12001", "campaign_name": "Dubai",
            "campaign_id": "C1", "source": "ad_agent", "customer_context": "Clicked the ad", "consent": True,
            "ad_platform": "Instagram", "product_interest": "Sea freight", "budget": "2 lakh",
            "favourite_port": "Chennai", **changes}


def outreach(**changes) -> dict:
    return {"lead_id": "OUT-9", "prospect_name": "A. Test", "phone": "+91 9000012001", "campaign_name": "Exporters",
            "source": "outreach_agent", "prospect_context": "Replied to email", "consent": True,
            "company": "Test Traders", "budget": "9 lakh", "location": "Salem", **changes}


def test_key_is_required_and_separate(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.post(AD, json=ad()).status_code == 401
    assert client.post(AD, json=ad(), headers=OUT_KEY).status_code == 401
    monkeypatch.delenv("AD_AGENT_API_KEY")
    assert client.post(AD, json=ad(), headers={"X-Agent-Key": ""}).status_code == 503


@pytest.mark.parametrize("change", [{"campaign_id": ""}, {"source": "outreach_agent"}, {"consent": None},
                                    {"customer_context": ""}, {"phone_number": "12"}])
def test_bad_input_is_refused_and_nothing_stored(client: TestClient, engine: Engine, change: dict) -> None:
    assert client.post(AD, json=ad(**change), headers=AD_KEY).status_code == 422
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(m.Lead)) == 0


def test_both_agents_one_record(client: TestClient, engine: Engine) -> None:
    first = client.post(AD, json=ad(), headers=AD_KEY)
    second = client.post(OUTREACH, json=outreach(), headers=OUT_KEY)
    assert (first.status_code, first.json()["intro_queued"]) == (201, True)
    assert (second.status_code, second.json()["duplicate"], second.json()["intro_queued"]) == (200, True, False)

    record_id = first.json()["lead_record_id"]
    data = client.get(f"/lead-inputs/{record_id}").json()
    assert (data["original_source"], data["sources"]) == ("ad_agent", ["ad_agent", "outreach_agent"])
    # what was known stays; gaps are filled
    assert (data["lead_id"], data["name"], data["budget"], data["location"]) == ("AD-1", "Asha Test", "2 lakh", "Salem")
    assert data["details"]["ad"]["ad_platform"] == "Instagram"
    assert data["details"]["outreach"]["company"] == "Test Traders"
    assert data["extra"] == {"favourite_port": "Chennai"}
    assert [h["campaign_name"] for h in data["history"]] == ["Dubai", "Exporters"]
    assert len(client.get("/lead-inputs").json()) == 1

    chat = client.get(f"/conversations/{data['conversation_id']}").json()
    assert len(chat["messages"]) == 2 and "Sea freight" in chat["messages"][0]["text"]
    assert chat["answers"]["budget"] == "2 lakh"


def test_without_consent_it_is_stored_and_silent(client: TestClient, engine: Engine) -> None:
    assert client.post(AD, json=ad(consent=False), headers=AD_KEY).json()["intro_queued"] is False
    # a later yes from the other agent does not undo a no
    assert client.post(OUTREACH, json=outreach(), headers=OUT_KEY).json()["intro_queued"] is False
    with Session(engine) as s:
        assert s.scalars(select(m.Lead)).one().consent is False
        assert s.scalars(select(m.Message)).all() == []


def test_model_gets_background_without_contact_details(client: TestClient, engine: Engine) -> None:
    client.post(AD, json=ad(customer_message="Need a quote, about Rs 5000", email="asha@example.test"), headers=AD_KEY)
    with Session(engine) as s:
        text = brain._background(s, "919000012001")
    assert "Clicked the ad" in text and "Dubai" in text
    assert "919000012001" not in text and "asha@example.test" not in text and "5000" not in text


def test_deletion_request_removes_the_records_too(client: TestClient, engine: Engine) -> None:
    client.post(AD, json=ad(), headers=AD_KEY)
    assert conversations.delete_person(engine, "9000012001") == 1
    with Session(engine) as s:
        for model in (m.Lead, m.LeadInput, m.Conversation, m.Message):
            assert s.scalar(select(func.count()).select_from(model)) == 0
