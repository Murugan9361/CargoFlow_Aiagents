"""Collect, then wait for the owner's approval, then send. Nothing goes to Outreach before that.

Fake models, fake websites and a fake Redis are used here, in tests only."""
import json
import re
import time as _time
from types import SimpleNamespace

import pytest
from conftest import make_settings
from cryptography.fernet import Fernet
from fakeredis import FakeAsyncRedis
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_general_search import FILLER, general_run, org  # noqa: F401
from test_handoff_flow import hospitals, urls  # noqa: F401
from test_real_flow import KEY, Scripted, make_run  # noqa: F401
from test_review_handoff import company, published, rig  # noqa: F401
from test_web_pipeline import FakeWeb, FakeSearch  # noqa: F401

from app import intent, models as m
from app.brief import SearchBrief
from app.db import Base
from app.intent import Decision, classify
from app.kit import kit
from app.main import app, runner
from app.services import gate, progress
from app.services.runner import Runner
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import EventType
from cargoflow_shared.keystore import SecretBox


# ---- a run in the middle of the flow, with the real chat reader and a model that must not be needed ----------


class NoModel(Scripted):
    """The agent's model. Approval phrases are read by code, so most tests never call it."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.calls = 0

    async def complete(self, **kw):
        self.calls += 1
        return await super().complete(**kw)

    async def turn(self, **kw):
        self.calls += 1
        return await super().turn(**kw)


@pytest.fixture
def waiting(monkeypatch):
    """Run 1 has finished collecting: three Verified rows (1, 2, 3) and one Unverified (4). The chat session owns it."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(m.ResearchRun(
            id=1, trigger="chat", status="completed", adapter_mode="web", flow_state="awaiting_approval",
            query={"what": "hospitals", "city": "Chennai"},
        ))
        session.flush()
        company(session, 1, "Kaveri Hospital")
        company(session, 2, "Vaigai College", "colleges", "Needs review")
        company(session, 3, "Palar Freight", "logistics companies")
        company(session, 4, "Silent Hotel", "hotels", "Needs review", email=None)
        session.commit()
    redis = FakeAsyncRedis()
    old = (kit._engine, kit._redis, app.state.runner, kit.box)
    kit._engine, kit._redis = engine, redis
    monkeypatch.setattr(kit, "box", SecretBox(Fernet.generate_key().decode()))
    model = NoModel()
    monkeypatch.setattr(kit, "provider_factory", lambda provider, name, key: model)
    started = []

    async def fake_start(trigger, city=None, brief=None, **_):
        started.append((city, brief))
        return SimpleNamespace(id=99, adapter_mode="web")

    monkeypatch.setattr(runner, "start", fake_start)
    app.state.runner = Runner(make_settings(), engine=engine)
    with TestClient(app) as client:
        _time.sleep(0.4)
        assert client.put("/agent/secret", json={"api_key": KEY}).status_code == 200
        sid = client.post("/chat/sessions", json={"title": "t"}).json()["id"]
        with Session(engine) as s:
            s.get(m.ResearchRun, 1).session_id = sid
            s.commit()
        yield SimpleNamespace(client=client, engine=engine, redis=redis, sid=sid, model=model, started=started)
    kit._engine, kit._redis, app.state.runner, kit.box = old
    engine.dispose()


def say(w, text, sid=None) -> dict:
    """What the owner sees in the chat after sending `text`: the reply, and the actions that ran."""
    body = w.client.post(f"/chat/sessions/{sid or w.sid}/messages", json={"content": text}).text
    result = re.search(r"event: result\r?\ndata: (.*)", body)
    assert result, body
    reply = json.loads(result.group(1))
    return {"text": reply["summary"], "payload": reply.get("payload") or {}, "body": body, "reply": reply}


def sent(w) -> list[str]:
    return sorted(p["lead_id"] for p in published(w.client, w.redis))


def state(w, run=1) -> str:
    return w.client.get(f"/runs/{run}/gate").json()["state"]


# ---- the phrases, read to one validated structure ------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("approve", Decision(intent="approve_all")),
        ("Approve all", Decision(intent="approve_all")),
        ("yes send", Decision(intent="approve_all")),
        ("approve all verified", Decision(intent="approve_all")),
        ("Approve all verified.", Decision(intent="approve_all")),
        ("send all", Decision(intent="approve_all")),
        ("approve 1, 3 and 5", Decision(intent="approve_selected", rows=[1, 3, 5])),
        ("send rows 2 and 4", Decision(intent="approve_selected", rows=[2, 4])),
        ("approve the first and third", Decision(intent="approve_selected", rows=[1, 3])),
        ("send only the ones with email", Decision(intent="approve_selected", only="email")),
        ("reject 2", Decision(intent="reject", rows=[2])),
        ("remove the third one", Decision(intent="reject", rows=[3])),
        ("reject all", Decision(intent="reject", everything=True)),
        ("ready to send data to outreach agent", Decision(intent="send_to_outreach")),
        ("ready to send a data to outreach agent", Decision(intent="send_to_outreach")),
        ("send to outreach", Decision(intent="send_to_outreach")),
        ("push to outreach", Decision(intent="send_to_outreach")),
        ("show ready", Decision(intent="show_ready")),
        ("what is ready?", Decision(intent="show_ready")),
        ("cancel", Decision(intent="cancel")),
        ("not now", Decision(intent="not_now")),
        ("yes", Decision(intent="confirm")),
    ],
)
def test_phrases_become_one_validated_decision(text, expected) -> None:
    assert classify(text) == expected


@pytest.mark.parametrize("text", ["find 10 colleges in Chennai", "IT companies in guindy, chennai", "hello", "how does verify work?", ""])
def test_a_search_or_a_question_is_not_an_approval(text) -> None:
    assert classify(text) is None


# ---- collecting ends by waiting -------------------------------------------------------------------------------


async def test_a_finished_collection_waits_and_publishes_nothing(general_run, session) -> None:
    sites = hospitals(5)
    run = await general_run(SearchBrief(what="hospitals", limit=5), FakeWeb(*sites), FakeSearch(urls(sites)))
    assert run.status == "completed" and run.flow_state == "awaiting_approval"
    assert session.scalar(select(func.count()).select_from(kit.m.HandoffLog)) == 0  # nothing offered to Outreach
    snap = progress.snapshot(session, run)
    outreach = next(s for s in snap["stages"] if s["key"] == "outreach")
    assert outreach["state"] == "waiting" and outreach["note"] == "Waiting for your approval · 5 ready"
    assert snap["gate"]["ready"] == 5 and snap["gate"]["phones"] >= 5 and snap["gate"]["open"] is True


async def test_fifty_nine_discovered_reach_verify_and_review_and_the_funnel_adds_up(general_run, session) -> None:
    """The screenshot: 59 found and nothing after it. Every candidate is counted once, with the same run id."""
    good = hospitals(12)
    junk = [f"https://www.justdial.com/x{i}" for i in range(31)] + [f"https://gone{i}.in/" for i in range(16)]
    run = await general_run(SearchBrief(what="hospitals", limit=10), FakeWeb(*good), FakeSearch([*junk, *urls(good)]))
    funnel = progress.snapshot(session, run)["funnel"]
    assert funnel["discovered"] == 59
    assert funnel["discovered"] == (
        funnel["dropped_discover"] + funnel["dropped_verify"] + funnel["dropped_review"] + funnel["saved"] + funnel["undecided"]
    )
    assert funnel["saved"] == 10 and funnel["undecided"] == 0 and funnel["ready"] == 10
    candidates = list(session.scalars(select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run.id)))
    assert len(candidates) == 59 and all(c.status in ("saved", "dropped") for c in candidates)
    assert run.flow_state == "awaiting_approval"


async def test_zero_verified_rows_say_why_nothing_is_waiting(general_run, session) -> None:
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(), FakeSearch(["https://closed.in/", "https://www.justdial.com/x"]))
    assert run.flow_state == "nothing_to_send" and run.flow_note and "Try a wider area" in run.flow_note
    snap = progress.snapshot(session, run)
    assert next(s for s in snap["stages"] if s["key"] == "outreach")["state"] == "skipped"
    assert snap["gate"]["ready"] == 0 and snap["gate"]["open"] is False


async def test_a_repeat_search_explains_that_the_organisations_were_saved_before(general_run, session) -> None:
    sites = hospitals(3)
    first = await general_run(SearchBrief(what="hospitals", limit=3), FakeWeb(*sites), FakeSearch(urls(sites)))
    assert first.flow_state == "awaiting_approval"
    again = await general_run(SearchBrief(what="hospitals", limit=3), FakeWeb(*sites), FakeSearch(urls(sites)))
    assert again.flow_state == "nothing_to_send"
    assert "3 matching organisations were already saved by an earlier search" in again.flow_note
    assert f"(run {first.id})" in again.flow_note and "3 can still be reviewed in Search History" in again.flow_note
    assert progress.snapshot(session, again)["summary"].startswith("I found no new organisations")


async def test_there_is_no_automatic_approval_anywhere(general_run, session) -> None:
    sites = hospitals(2)
    run = await general_run(SearchBrief(what="hospitals", limit=2), FakeWeb(*sites), FakeSearch(urls(sites)))
    assert run.flow_state == "awaiting_approval"
    assert not any(r.review_status for r in session.scalars(select(m.ResearchResult)))
    from app.routers import AgentSettings
    from app.services.runner import Runner as R

    assert "auto_approve_verified" not in AgentSettings.model_fields
    assert not hasattr(R, "auto_approve") and not hasattr(R, "after_run")


def test_the_waiting_state_survives_a_reload_a_restart_and_search_history(waiting) -> None:
    w = waiting
    first = w.client.get("/runs/1").json()
    with Session(w.engine) as s:  # what is stored, not what the page remembers
        assert s.get(m.ResearchRun, 1).flow_state == "awaiting_approval"
    app.state.runner = Runner(make_settings(), engine=w.engine)  # a new process knows nothing in memory
    again = w.client.get("/runs/1").json()
    assert again["gate"] == first["gate"] and again["rows"] == first["rows"]
    assert again["gate"]["state"] == "awaiting_approval" and again["gate"]["ready"] == 3
    ids = [r["id"] for r in w.client.get("/history").json()["items"]] if "items" in w.client.get("/history").json() else None
    assert ids is None or 1 in ids


# ---- the bar --------------------------------------------------------------------------------------------------


def test_the_bar_publishes_one_event_per_ticked_verified_row(waiting) -> None:
    w = waiting
    assert sent(w) == []
    out = w.client.post("/runs/1/approve", json={"company_ids": [1, 3]}).json()
    assert out["sent"] == 2 and out["message"].startswith("Approved 2. Outreach is offline: 2 queued.")
    assert sent(w) == ["R-1", "R-3"]
    gate_now = out["gate"]
    assert gate_now["ready"] == 1 and gate_now["state"] == "awaiting_approval"  # row 2 still waits for the owner
    assert w.client.get("/companies/2").json()["review_status"] is None


def test_approve_all_verified_sends_every_verified_row_and_not_the_unverified_one(waiting) -> None:
    w = waiting
    out = w.client.post("/runs/1/approve").json()
    assert out["sent"] == 3 and sent(w) == ["R-1", "R-2", "R-3"]
    assert out["gate"]["state"] == "sent" and out["gate"]["sent"] == 3
    assert w.client.get("/runs/1").json()["gate"]["sent_at"]
    assert w.client.get("/companies/4").json()["review_status"] is None


def test_a_double_click_a_retry_and_a_repeated_request_send_each_lead_once(waiting) -> None:
    w = waiting
    for _ in range(3):
        w.client.post("/runs/1/approve")
    again = w.client.post("/runs/1/approve", json={"company_ids": [1]}).json()
    assert again["sent"] == 0 and "already went to the Outreach Agent" in again["message"]
    assert sent(w) == ["R-1", "R-2", "R-3"]


def test_the_unverified_row_cannot_be_approved_by_the_bar_the_api_or_the_chat(waiting) -> None:
    w = waiting
    refused = w.client.post("/runs/1/approve", json={"company_ids": [4]})
    assert refused.status_code == 409 and "None of those can be approved: row 4" in refused.json()["detail"]
    assert w.client.post("/results/4/approve").status_code == 409
    text = say(w, "approve 4")["text"]
    assert "None of those can be approved" in text and "row 4" in text
    assert sent(w) == [] and w.model.calls == 0


def test_a_crash_in_the_middle_of_sending_resumes_with_only_the_rest(waiting, monkeypatch) -> None:
    w = waiting
    real, calls = kit.send_to_outreach, []

    async def dies_on_the_second(company_id, actor):
        calls.append(company_id)
        if len(calls) == 2:
            raise RuntimeError("the service was killed")
        return await real(company_id, actor)

    monkeypatch.setattr(kit, "send_to_outreach", dies_on_the_second)
    with pytest.raises(RuntimeError):
        w.client.post("/runs/1/approve")
    assert sent(w) == ["R-1"] and state(w) == "sending"
    monkeypatch.setattr(kit, "send_to_outreach", real)
    assert w.client.portal.call(kit.resume_sending) == 1  # what the service does when it starts again
    assert sent(w) == ["R-1", "R-2", "R-3"]  # each once: the first was not sent again
    assert state(w) == "sent"


def test_rejecting_rows_sends_nothing_and_closes_a_run_with_nothing_left(waiting) -> None:
    w = waiting
    out = w.client.post("/runs/1/reject", json={"company_ids": [1, 2, 3]}).json()
    assert out["message"].startswith("Rejected rows 1, 2, 3") and sent(w) == []
    assert out["gate"]["state"] == "nothing_to_send" and out["gate"]["ready"] == 0


def test_cancel_closes_the_run_and_sends_nothing(waiting) -> None:
    w = waiting
    assert w.client.post("/runs/1/cancel").json()["gate"]["state"] == "cancelled"
    assert w.client.post("/runs/1/approve").status_code == 409
    assert sent(w) == []


def test_not_now_keeps_the_leads_waiting(waiting) -> None:
    w = waiting
    out = w.client.post("/runs/1/not-now").json()
    assert out["gate"]["state"] == "awaiting_approval" and out["gate"]["ready"] == 3 and sent(w) == []


def test_the_audit_log_records_who_approved_what_and_what_was_sent(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/reject", json={"company_ids": [3]})
    w.client.post("/runs/1/approve")
    with Session(w.engine) as s:
        entries = {a.action: a for a in s.scalars(select(kit.m.AuditLog)) if a.action.startswith("run.")}
    assert entries["run.rejected"].detail["company_ids"] == [3]
    assert entries["run.approved"].actor == "owner" and entries["run.approved"].detail["company_ids"] == [1, 2]
    assert entries["run.sent"].detail["company_ids"] == [1, 2] and entries["run.sent"].detail["via"] == "page"
    assert KEY not in json.dumps([a.detail for a in entries.values()])


def test_the_payload_is_the_shared_model_with_evidence_and_an_idempotency_key(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/approve", json={"company_ids": [1]})
    (event,) = published(w.client, w.redis)
    payload = event["payload"]
    assert payload["idempotency_key"] == "research-lead:1" and payload["verified"] is True
    assert payload["approved_by"] == "owner" and payload["approved_at"] and payload["run_id"] == 1
    assert payload["email"] == "info@example.in" and payload["sources"][0]["url"] == "https://example.in/contact"
    assert set(payload) >= {"organisation", "organisation_type", "place", "city", "address", "website", "emails", "phones",
                            "contact_role", "correlation_id"}


# ---- Outreach stopped, then started --------------------------------------------------------------------------


def test_leads_wait_in_the_stream_while_outreach_is_offline_and_arrive_once_when_it_is_back(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/approve")
    before = w.client.get("/runs/1/gate").json()
    assert before["outreach"]["online"] is False and before["outreach"]["queued"] == 3 and before["outreach"]["arrived"] == 0

    got: list[str] = []

    async def handle(event) -> None:
        got.append(event.payload["lead_id"])

    async def outreach_comes_back() -> None:
        bus = EventBus(w.redis, "outreach-agent", prefix=kit.bus_prefix)
        await bus.subscribe([EventType.LEAD_HANDOFF])
        await bus.consume_once({EventType.LEAD_HANDOFF: handle})
        await bus.consume_once({EventType.LEAD_HANDOFF: handle})  # reading again finds nothing new

    w.client.portal.call(outreach_comes_back)
    assert sorted(got) == ["R-1", "R-2", "R-3"]  # each exactly once
    after = w.client.get("/runs/1/gate").json()
    assert after["outreach"]["online"] is True and after["outreach"]["arrived"] == 3 and after["outreach"]["queued"] == 0


# ---- the chat ------------------------------------------------------------------------------------------------


def test_ready_to_send_data_to_outreach_shows_the_card_and_sends_nothing(waiting) -> None:
    w = waiting
    said = say(w, "ready to send a data to outreach agent")
    assert "Ready to send 3 verified leads to the Outreach Agent" in said["text"] and "Nothing has been sent" in said["text"]
    assert said["payload"]["approval_prompt"] is True and said["payload"]["ready"] == 3
    assert "I can search for" not in said["text"]
    assert sent(w) == [] and state(w) == "awaiting_approval" and w.model.calls == 0 and w.started == []


def test_yes_after_the_card_sends_and_says_exactly_what_happened(waiting) -> None:
    w = waiting
    say(w, "send to outreach")
    said = say(w, "yes")
    assert said["text"] == (  # no Outreach is listening in this test
        "Approved 3. Outreach is offline: 3 queued. They will arrive when it is back. "
        "Nothing is emailed until you approve the drafts."
    )
    assert sent(w) == ["R-1", "R-2", "R-3"] and state(w) == "sent"
    again = say(w, "yes send")["text"]  # a duplicate message sends nothing
    assert again == "Nothing is waiting for approval. 3 leads from this search already went to the Outreach Agent."
    assert sent(w) == ["R-1", "R-2", "R-3"]


def test_a_bare_yes_without_the_card_asks_first(waiting) -> None:
    w = waiting
    assert "you have not asked me to send them" in say(w, "yes")["text"]
    assert sent(w) == []


@pytest.mark.parametrize("phrase", ["approve", "approve all", "yes send", "approve all verified"])
def test_approve_all_phrases_send_every_verified_lead(waiting, phrase) -> None:
    w = waiting
    assert say(w, phrase)["text"].startswith("Approved 3. Outreach is offline: 3 queued.")
    assert sent(w) == ["R-1", "R-2", "R-3"] and w.model.calls == 0 and w.started == []


def test_approve_some_rows_names_what_was_sent_and_what_was_not(waiting) -> None:
    w = waiting
    text = say(w, "approve 1, 3 and 4")["text"]
    assert text.startswith("Approved 2. Outreach is offline: 2 queued.")
    assert "Row 4 was Unverified and was not sent" in text
    assert sent(w) == ["R-1", "R-3"]
    assert "There is no row 9" in say(w, "approve 9")["text"]


def test_send_only_the_ones_with_email(waiting) -> None:
    w = waiting
    assert say(w, "send only the ones with email")["text"].startswith("Approved 3. Outreach is offline: 3 queued.")
    assert say(w, "approve only the ones with phone")["text"].startswith("Nothing is waiting")


def test_reject_by_number_and_by_word(waiting) -> None:
    w = waiting
    assert say(w, "reject 2")["text"].startswith("Rejected row 2. It was not sent and will not be.")
    assert say(w, "remove the third one")["text"].startswith("Rejected row 3.")
    assert say(w, "approve all")["text"].startswith("Approved 1. Outreach is offline: 1 queued.")
    assert sent(w) == ["R-1"]


def test_show_ready_lists_without_changing_anything(waiting) -> None:
    w = waiting
    text = say(w, "show ready")["text"]
    assert text.startswith("3 ready to send: 1. Kaveri Hospital") and "1 more is Unverified or already decided and cannot be sent" in text
    assert sent(w) == [] and state(w) == "awaiting_approval"


def test_cancel_in_the_chat_cancels_and_sends_nothing(waiting) -> None:
    w = waiting
    assert say(w, "cancel")["text"] == "Cancelled the run. Nothing was sent."
    assert state(w) == "cancelled" and sent(w) == []
    assert say(w, "approve all")["text"].startswith("That run was cancelled")


def test_approve_with_no_waiting_run_starts_no_search_and_sends_nothing(waiting) -> None:
    w = waiting
    other = w.client.post("/chat/sessions", json={"title": "empty"}).json()["id"]  # a chat that has searched for nothing
    for phrase in ("approve", "send", "approve all verified", "send to outreach", "yes send"):
        assert say(w, phrase, other)["text"] == intent.NOTHING_WAITING
    assert w.started == [] and sent(w) == [] and w.model.calls == 0


def test_a_message_the_rules_cannot_read_goes_to_the_model_which_only_labels_it(waiting) -> None:
    w = waiting
    w.model.replies = [{"intent": "approve_selected", "rows": [1, 2]}, {"intent": "approve_all"}]
    # The model may only ask for what the owner's own words contain: "please send the first two" has "send".
    assert say(w, "please could you push the first two across")["text"].startswith("Approved 2. Outreach is offline: 2 queued.")
    # "looks good" holds no approval word, so a model that says approve_all only brings up the card.
    said = say(w, "looks good to me, carry on")
    assert said["payload"].get("approval_prompt") is True and sent(w) == ["R-1", "R-2"]
    assert w.model.calls == 2


def test_a_model_answer_that_is_not_a_known_intent_is_refused(waiting) -> None:
    w = waiting
    w.model.replies = [{"intent": "wire_the_money"}]
    body = w.client.post(f"/chat/sessions/{w.sid}/messages", json={"content": "do something odd about the leads"}).text
    assert "decide_run" not in body and "start_run" not in body  # nothing ran
    assert sent(w) == [] and w.started == [] and state(w) == "awaiting_approval"


def test_a_search_sentence_still_starts_a_search(waiting) -> None:
    w = waiting
    say(w, "find 10 hospitals in Chennai")
    assert [(c, b.what) for c, b in w.started] == [("Chennai", "hospitals")]
    assert sent(w) == []


# ---- secrets and the other agents' routes -----------------------------------------------------------------------


def test_the_api_key_is_in_no_gate_response_chat_reply_or_page(waiting, caplog) -> None:
    w = waiting
    bodies = [
        w.client.get("/runs/1").text, w.client.get("/runs/1/gate").text, w.client.post("/runs/1/approve").text,
        say(w, "show ready")["body"], w.client.get("/runs/1/candidates").text,
    ]
    assert not any(KEY in b or "sk-test" in b for b in bodies) and KEY not in caplog.text


def test_only_the_outreach_route_is_open_from_research(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/approve", json={"company_ids": [1]})
    sid = w.client.post("/chat/sessions", json={"title": "t", "lead_id": "R-3"}).json()["id"]
    for target in ("closing", "qualifier", "whatsapp"):
        assert w.client.post(f"/chat/sessions/{sid}/handoff", json={"to": target, "reason": "x"}).status_code in (403, 409, 422)
    assert [p["to"] for p in published(w.client, w.redis)] == ["outreach"]
