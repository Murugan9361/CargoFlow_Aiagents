"""The real flow: chat -> agent key -> run -> approval -> Outreach. Fake models are used here, in tests only."""

import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from cargoflow_shared.adapters import AdapterError
from cargoflow_shared.keystore import SecretBox
from cargoflow_shared.llm import providers as llm
from cargoflow_shared.schemas import LeadPayload
from conftest import FakeModel
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_review_handoff import company, generic_handoff, published, rig, send  # noqa: F401

from app import models as m
from app.adapters.web.osm import OpenStreetMap
from app.db import Base
from app.kit import kit
from app.main import app, runner
from app.services import progress

KEY = "sk-test-SECRETSECRETSECRET1234"


class Scripted:
    """The agent's own model, scripted. Each call answers with the next reply."""

    name, model, is_mock = "anthropic", "claude-sonnet-5-5", False

    def __init__(self, *replies: dict | Exception) -> None:
        self.replies = list(replies)

    async def complete(self, *, system, messages, schema, max_tokens):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return llm.Completion(llm._validate(schema, reply), llm.Usage(1, 1))  # as the real providers do

    async def ping(self) -> None:
        return None


@pytest.fixture
def chat(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old = kit._engine
    kit._engine = engine
    box = SecretBox(Fernet.generate_key().decode())
    monkeypatch.setattr(kit, "box", box)
    started = []

    async def fake_start(trigger, city=None, brief=None, **_):
        started.append((city, brief))
        return SimpleNamespace(id=7, adapter_mode="web")

    monkeypatch.setattr(runner, "start", fake_start)
    with TestClient(app) as client:
        yield client, monkeypatch, started
    kit._engine = old
    engine.dispose()


def give_key(client, monkeypatch, *replies):
    model = Scripted(*replies)
    monkeypatch.setattr(kit, "provider_factory", lambda provider, name, key: model)
    assert client.put("/agent/secret", json={"api_key": KEY}).status_code == 200
    return model


def say(client, sid, text) -> str:
    return client.post(f"/chat/sessions/{sid}/messages", json={"content": text}).text


def session_id(client) -> str:
    return client.post("/chat/sessions", json={"title": "t"}).json()["id"]


def search(**kw) -> dict:
    return {"intent": "search", **kw}


def test_one_line_with_everything_starts_a_run_at_once(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="hospitals", city="Chennai", count=10))
    body = say(client, session_id(client), "find 10 hospitals in Chennai")
    assert "event: action" in body and '"name": "start_run"' in body
    assert [(c, b.what, b.limit) for c, b in started] == [("Chennai", "hospitals", 10)]


def test_a_bare_kind_makes_the_agent_ask_where_and_then_runs_with_the_default_count(chat) -> None:
    client, mp, started = chat
    give_key(
        client, mp,
        search(organisation_type="hospitals", missing=["city", "count"]),
        search(organisation_type="hospitals", city="Chennai", missing=["count"]),
    )
    sid = session_id(client)
    first = say(client, sid, "hospitals")
    assert "Which Indian city" in first and "How many" not in first and not started
    second = say(client, sid, "Chennai")
    assert "default of 10" in second and started[0][1].limit == 10


def test_the_model_cannot_add_a_place_or_a_number_the_owner_never_typed(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="hospitals", city="Mumbai", count=50))
    body = say(client, session_id(client), "hospitals")
    assert "Which Indian city" in body and not started


def test_a_model_answer_that_does_not_match_the_schema_is_refused(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, {"intent": "dance"})
    body = say(client, session_id(client), "find 10 hospitals in Chennai")
    assert "event: error" in body and "event: action" not in body and not started


@pytest.mark.parametrize(
    "failure,words",
    [
        (llm.ProviderAuthError("OpenAI rejected the key"), "invalid"),
        (llm.ProviderError("OpenAI returned HTTP 429"), "rate limit"),
    ],
    ids=["invalid-key", "rate-limit"],
)
def test_clear_errors_for_a_bad_key_and_a_rate_limit(chat, failure, words) -> None:
    from app import ai

    async def no_sleep(seconds):
        return None

    client, mp, started = chat
    mp.setattr(ai.asyncio, "sleep", no_sleep)
    give_key(client, mp, failure, failure, failure)  # a rate limit that does not clear is still reported
    body = say(client, session_id(client), "find 10 hospitals in Chennai")
    assert words in body.lower() and "event: action" not in body and not started


def test_the_spend_cap_stops_the_chat_with_a_clear_message(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="hospitals", city="Chennai", count=10))
    client.put("/agent/settings", json={"daily_token_cap": 1})
    say(client, session_id(client), "find 10 hospitals in Chennai")  # uses the token it was allowed
    body = say(client, session_id(client), "find 10 hotels in Chennai")
    assert "paused" in body.lower() and len(started) == 1


def test_the_key_never_appears_in_a_response_or_a_log(chat, caplog) -> None:
    client, mp, _ = chat
    caplog.set_level(logging.DEBUG)
    give_key(client, mp, search(organisation_type="hospitals", city="Chennai", count=10))
    seen = [
        client.get("/agent/secret").text,
        client.get("/agent/settings").text,
        client.post("/agent/secret/test").text,
        say(client, session_id(client), "find 10 hospitals in Chennai"),
    ]
    assert all(KEY not in text for text in seen)
    assert KEY not in caplog.text
    assert json.loads(seen[0])["agent"]["last4"] == KEY[-4:] and "using the agent key" in seen[1]


# ---- Overpass --------------------------------------------------------------------------------


def osm(handler) -> OpenStreetMap:
    async def no_sleep(_: float) -> None:
        return None

    return OpenStreetMap(
        "https://nominatim.test", "https://a.test/api, https://b.test/api, https://c.test/api",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=no_sleep,
    )


def nominatim(request):
    return httpx.Response(200, json=[{"lat": "13.08", "lon": "80.27"}])


async def test_overpass_html_is_retried_on_another_server_and_then_succeeds() -> None:
    tried = []

    def handler(request):
        if "nominatim" in request.url.host:
            return nominatim(request)
        tried.append(request.url.host)
        if request.url.host != "c.test":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>busy</html>")
        assert request.headers["user-agent"].startswith("CargoFlow")
        element = {"type": "node", "id": 1, "lat": 13.09, "lon": 80.27, "tags": {"name": "Kaveri Hospital", "amenity": "hospital"}}
        return httpx.Response(200, json={"elements": [element]})

    places = await osm(handler).places(["hospitals"], "Chennai", None, None, 5, lambda _: None)
    assert tried == ["a.test", "b.test", "c.test"] and [p.name for p in places] == ["Kaveri Hospital"]


async def test_overpass_html_everywhere_fails_clearly_and_invents_nothing() -> None:
    def handler(request):
        if "nominatim" in request.url.host:
            return nominatim(request)
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>busy</html>")

    with pytest.raises(AdapterError, match=r"unreadable answer \(text/html\)"):
        await osm(handler).places(["hospitals"], "Chennai", None, None, 5, lambda _: None)


# ---- approval and Outreach -------------------------------------------------------------------


def add_company(engine, number, name, email_status="verified", name_status="verified", city_status="verified") -> None:
    with Session(engine) as session:
        company(session, number, name)
        row = session.get(m.CompanyFound, number)
        fields = {k: dict(v) for k, v in row.extra["fields"].items()}
        fields["email"]["status"], fields["company_name"]["status"] = email_status, name_status
        fields["location"]["status"] = city_status
        row.extra = {**row.extra, "fields": fields}
        session.commit()


@pytest.mark.parametrize(
    "email_status,name_status,city_status,reason",
    [
        ("unverified", "verified", "verified", "No email or phone"),
        ("verified", "unverified", "verified", "does not confirm"),
        ("verified", "verified", "unverified", "does not show Chennai"),
    ],
    ids=["contact-not-on-official-site", "name-not-confirmed", "city-not-confirmed"],
)
def test_an_unverified_row_cannot_be_approved_by_the_button_or_the_api(
    rig, email_status, name_status, city_status, reason
) -> None:
    client, engine, redis = rig
    add_company(engine, 6, "Doubtful Clinic", email_status, name_status, city_status)
    rows = {r["id"]: r for r in client.get("/results", params={"from": "2026-12-16", "to": "2026-12-17"}).json()["items"]}
    assert reason in rows[6]["blocked_reason"]  # the button shows "Cannot be approved" and this reason
    refused = client.post("/results/6/approve")
    assert refused.status_code == 409 and reason in refused.json()["detail"]
    assert send(client, 6)[0]["sent"] is False and published(client, redis) == []


def test_approving_a_verified_row_sends_one_full_payload_and_again_sends_nothing(rig) -> None:
    client, _, redis = rig
    assert client.post("/results/1/approve").json()["message"] == "Approved. 1 lead sent to the Outreach Agent."
    assert client.post("/results/1/approve").status_code == 200  # the same click twice
    send(client, 1, 1)
    (passed,) = published(client, redis)
    lead = LeadPayload.model_validate({k: v for k, v in passed["payload"].items() if k in LeadPayload.model_fields})
    assert (lead.organisation, lead.verified, lead.approved_by, lead.email) == ("Kaveri Hospital", True, "owner", "info@example.in")
    assert lead.sources[0].url == "https://example.in/contact" and lead.sources[0].fetched_at and lead.approved_at
    assert lead.run_id == 1 and lead.city == "Chennai" and lead.organisation_type == "hospitals"


def test_a_route_other_than_research_to_outreach_is_rejected(rig) -> None:
    client, _, redis = rig
    client.post("/results/1/approve")
    sid = client.post("/chat/sessions", json={"title": "t", "lead_id": "R-3"}).json()["id"]
    for target in ("closing", "qualifier", "whatsapp"):
        refused = client.post(f"/chat/sessions/{sid}/handoff", json={"to": target, "reason": "x"})
        assert refused.status_code in (403, 409, 422), target
    assert [p["to"] for p in published(client, redis)] == ["outreach"]  # only the one real approval


def test_approve_all_verified_sends_the_verified_and_leaves_the_rest(rig) -> None:
    client, engine, redis = rig
    add_company(engine, 6, "Doubtful Clinic", email_status="unverified")
    out = client.post("/results/approve-verified").json()
    assert out["approved"] == 3 and out["message"] == "Approved. 3 leads sent to the Outreach Agent."
    assert sorted(p["lead_id"] for p in published(client, redis)) == ["R-1", "R-2", "R-3"]
    assert client.get("/companies/6").json()["review_status"] is None


# ---- live progress and the chat's answer -----------------------------------------------------


def make_run(engine, **values) -> None:
    with Session(engine) as session:
        session.add(m.ResearchRun(id=2, trigger="chat", adapter_mode="web", query={"what": "hospitals", "city": "Chennai"}, **values))
        session.commit()


def test_the_chat_answer_is_written_from_the_counts_in_code(rig) -> None:
    client, engine, _ = rig
    with Session(engine) as session:
        session.get(m.ResearchRun, 1).query = {"what": "hospitals", "city": "Chennai"}
        session.commit()
        snap = progress.snapshot(session, session.get(m.ResearchRun, 1))
    assert snap["counts"] == {"organisations": 4, "with_contact": 3, "verified": 3, "duplicates_removed": 1, "approved": 0, "sent": 0}
    assert snap["summary"] == (
        "Found 4 organisations in Chennai. 3 have a public email or phone. "
        "1 has none, and I have not guessed any. Review and approve on the left."
    )


def test_an_empty_run_says_so_plainly(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="completed", stage="prepare", alert="OpenStreetMap was unavailable: all servers failed.")
    with Session(engine) as session:
        snap = progress.snapshot(session, session.get(m.ResearchRun, 2))
    assert snap["counts"]["organisations"] == 0 and snap["summary"].startswith("I found no organisations in Chennai.")


def test_search_history_reopens_a_past_run_with_its_own_rows(rig) -> None:
    client, engine, _ = rig
    make_run(engine, status="completed", stage="prepare")
    history = client.get("/history").json()
    assert {s["id"] for s in history["searches"]} == {1, 2}
    assert {r["id"] for r in client.get("/results", params={"from": "2026-12-01", "to": "2026-12-31", "run": 1}).json()["items"]}
    assert client.get("/results", params={"from": "2026-12-01", "to": "2026-12-31", "run": 2}).json()["items"] == []




def test_a_brief_rate_limit_is_retried_so_the_owner_does_not_have_to(chat, monkeypatch) -> None:
    from app import ai

    slept = []

    async def no_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(ai.asyncio, "sleep", no_sleep)
    client, mp, started = chat
    give_key(client, mp, llm.ProviderError("OpenAI returned HTTP 429"),
             search(organisation_type="hospitals", city="Chennai", count=10))
    body = say(client, session_id(client), "find 10 hospitals in Chennai")
    assert "rate limit" not in body.lower() and '"name": "start_run"' in body and slept == [3.0]


@pytest.mark.parametrize(
    "said,usual",
    [
        ("tech institutes", "engineering colleges"),
        ("Technical Institutes", "engineering colleges"),
        ("engineering colleges", "engineering colleges"),
        ("IT training institutes", "computer training institutes"),
        ("clinics", "clinics"),
        ("hospitals", "hospitals"),
        ("cost accountants", "cost accountants"),
    ],
)
def test_a_vague_phrase_becomes_the_usual_category(said, usual) -> None:
    from app.brief import usual_category

    assert usual_category(said) == usual


def test_the_chat_searches_for_the_usual_category_even_if_the_model_kept_the_vague_phrase(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="tech institutes", city="Chennai", count=15))
    body = say(client, session_id(client), "find 15 tech institutes in chennai")
    assert [(c, b.what, b.limit) for c, b in started] == [("Chennai", "engineering colleges", 15)]
    assert "engineering colleges" in body
