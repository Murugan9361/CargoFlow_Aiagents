"""The calling queue: permission first, two tries, and the route each outcome takes."""

import pytest
from app.db import Base
from app.kit import kit
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture
def client():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old, kit._engine = kit._engine, engine
    sent: list[dict] = []

    async def fake_deliver(handoff_id: str):  # no Redis in this test: the log row is what we check
        return {"id": handoff_id}

    kit.deliver = fake_deliver  # type: ignore[method-assign]
    yield TestClient(app)
    kit._engine = old
    engine.dispose()


def queue(c: TestClient, lead: str = "L1", **kw):
    body = {"lead_id": lead, "company": "Sample Co", "contact": "Asha", "phone": "+91 90000 00000", **kw}
    return c.post("/calls", json=body).json()


def outbox(c: TestClient) -> list[dict]:
    return c.get("/outbox").json()


def test_a_lead_who_asked_for_a_call_is_queued(client: TestClient) -> None:
    r = queue(client, asked_for_call=True)
    assert r["status"] == "queued" and r["routed_to"] is None and r["already_queued"] is False


def test_unknown_consent_is_blocked_and_goes_to_nurture(client: TestClient) -> None:
    r = queue(client)
    assert r["status"] == "blocked" and r["routed_to"] == "nurture"
    assert "cold calls" in r["permission_reason"]
    assert [o["to"] for o in outbox(client)] == ["nurture"]


def test_do_not_disturb_wins_over_consent(client: TestClient) -> None:
    r = queue(client, consent=True, asked_for_call=True, dnd=True)
    assert r["status"] == "blocked" and r["routed_to"] == "nurture"


def test_a_lead_is_queued_once(client: TestClient) -> None:
    queue(client, asked_for_call=True)
    assert queue(client, asked_for_call=True)["already_queued"] is True
    assert len(client.get("/calls").json()) == 1


def test_a_connected_call_goes_to_the_qualifier(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "connected", "summary": "Needs it this quarter", "duration_s": 250}).json()
    assert r["status"] == "connected" and r["routed_to"] == "qualifier" and r["attempts"] == 1
    assert client.post(f"/calls/{cid}/outcome", json={"outcome": "connected"}).status_code == 409  # no second call


@pytest.mark.parametrize(("word", "trigger"), [("price", "asks_price"), ("demo", "asks_demo"), ("upset", "upset"), ("person", "asks_person")])
def test_an_escalation_goes_to_handoff(client: TestClient, word: str, trigger: str) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "connected", "escalate": word}).json()
    assert r["status"] == "escalated" and r["routed_to"] == "handoff"
    assert outbox(client)[0]["trigger"] == trigger


def test_no_answer_is_retried_once_then_goes_to_nurture(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    first = client.post(f"/calls/{cid}/outcome", json={"outcome": "no_answer"}).json()
    assert first["status"] == "no_answer" and first["routed_to"] is None
    second = client.post(f"/calls/{cid}/outcome", json={"outcome": "busy"}).json()
    assert second["status"] == "routed" and second["routed_to"] == "nurture" and second["attempts"] == 2


def test_a_callback_needs_a_time_and_books_the_mock_calendar(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    assert client.post(f"/calls/{cid}/outcome", json={"outcome": "callback"}).status_code == 422
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "callback", "callback_at": "2030-01-02T10:00:00"}).json()
    assert r["status"] == "callback" and r["calendar"]["mock"] is True


def test_permission_is_checked_again_before_the_dial(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    from app.models import Call

    kit.sync(lambda s: setattr(s.get(Call, cid), "dnd", True))  # the lead joined the DND list meanwhile
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "connected"}).json()
    assert r["status"] == "blocked" and r["routed_to"] == "nurture"


def test_stats_count_what_happened_and_invent_nothing(client: TestClient) -> None:
    empty = client.get("/calls/stats").json()
    assert empty["placed"] == 0 and empty["connect_rate"] is None and empty["avg_duration_s"] is None
    a = queue(client, "A", asked_for_call=True)["id"]
    b = queue(client, "B", asked_for_call=True)["id"]
    client.post(f"/calls/{a}/outcome", json={"outcome": "connected", "duration_s": 200})
    client.post(f"/calls/{b}/outcome", json={"outcome": "no_answer"})
    s = client.get("/calls/stats").json()
    assert s["placed"] == 2 and s["connected"] == 1 and s["connect_rate"] == 50 and s["avg_duration_s"] == 200
    assert sum(d["value"] for d in s["per_day"]) == 2


def test_leads_from_the_whatsapp_inbox_are_queued(client: TestClient) -> None:
    m = kit.m
    kit.sync(lambda s: s.add(m.InboxItem(handoff_id="h1", lead_id="W1", from_agent="whatsapp", kind="normal", reason="wants a call",
                                         payload={"company": "Wa Co", "asked_for_call": True, "consent": True}, correlation_id="c")))  # fmt: skip
    rows = client.get("/calls").json()
    assert [r["lead_id"] for r in rows] == ["W1"] and rows[0]["source"] == "whatsapp" and rows[0]["status"] == "queued"
    assert client.get("/inbox").json()["waiting"] == 0



# ---- the workspace screens: dial, transcript, demos, scripts, stats ---------------------------------------------


def test_dial_checks_permission_and_places_no_call(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/dial").json()
    assert r["status"] == "calling"
    assert client.post(f"/calls/{queue(client, 'X')['id']}/dial").status_code == 409  # blocked leads cannot be dialled


def test_a_transcript_and_a_demo_are_kept_and_deleted_on_request(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True, language="Tamil")["id"]
    r = client.post(f"/calls/{cid}/outcome", json={
        "outcome": "connected", "duration_s": 252, "owner": "Priya", "demo_at": "2030-01-02T11:00:00",
        "transcript": [{"who": "ai", "text": "Hello, I am the AI assistant."}, {"who": "lead", "text": "Yes, go ahead."}],
    }).json()  # fmt: skip
    assert len(r["transcript"]) == 2 and r["demo_calendar"] == "held" and r["demo_reminder"] == "not_yet"
    gone = client.delete(f"/calls/{cid}/recording").json()
    assert gone["transcript"] == [] and gone["status"] == "connected"  # the call record stays


def test_a_demo_needs_a_connected_call(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "no_answer", "demo_at": "2030-01-02T11:00:00"})
    assert r.status_code == 422


def test_no_answer_sets_a_retry_time(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "no_answer"}).json()
    assert r["retry_at"] and r["first_called_at"]


def test_stats_for_the_dashboard_and_reports(client: TestClient) -> None:
    a = queue(client, "A", asked_for_call=True, language="Tamil")["id"]
    client.post(f"/calls/{a}/outcome", json={"outcome": "connected", "duration_s": 100, "demo_at": "2030-01-02T11:00:00"})
    s = client.get("/calls/stats").json()
    assert s["requests_today"] == 1 and s["demos"] == 1 and s["demo_rate"] == 100 and s["on_time_pct"] == 100
    assert s["by_language"] == [{"name": "Tamil", "value": 1}] and s["recent"][0]["outcome"] == "Demo booked"


def test_scripts_start_as_drafts_and_can_be_published_and_rolled_back(client: TestClient) -> None:
    first = client.get("/scripts").json()
    assert [x["key"] for x in first["scripts"]] == ["opening", "qualifying", "book_demo", "busy"]
    assert all(x["status"] == "draft" for x in first["scripts"])
    ok = "Hello, I am the AI assistant of {company}. Is now a good time?"
    assert client.put("/scripts/opening", json={"body": ok}).json()["version"] == 2
    assert client.post("/scripts/opening/rollback").status_code == 409  # nothing earlier yet
    pub = client.post("/scripts/opening/publish").json()
    assert pub["status"] == "published" and pub["published_version"] == 2
    assert client.post("/scripts/opening/publish").status_code == 409  # nothing new to publish
    client.put("/scripts/opening", json={"body": ok + " I will be quick."})
    client.post("/scripts/opening/publish")
    back = client.post("/scripts/opening/rollback").json()
    assert back["body"] == ok and back["published_version"] == 2


def test_scripts_refuse_a_price_and_an_opening_without_the_ai_line(client: TestClient) -> None:
    client.get("/scripts")
    assert client.put("/scripts/book_demo", json={"body": "It costs Rs 5,000 per month"}).status_code == 422
    assert client.put("/scripts/opening", json={"body": "Hello, this is your supplier calling."}).status_code == 422
    assert client.put("/scripts/busy", json={"body": "  "}).status_code == 422


def test_a_script_test_places_no_call(client: TestClient) -> None:
    client.get("/scripts")
    t = client.post("/scripts/opening/test").json()
    assert "AI assistant of" in t["text"] and "{company}" not in t["text"] and "no call was placed" in t["note"]


def test_the_auto_call_switch_is_saved(client: TestClient) -> None:
    assert client.get("/calling/settings").json()["auto_call"] is True
    assert client.put("/calling/settings", json={"auto_call": False}).json()["auto_call"] is False


def test_times_with_a_zone_are_stored_as_utc(client: TestClient) -> None:
    cid = queue(client, asked_for_call=True)["id"]
    r = client.post(f"/calls/{cid}/outcome", json={"outcome": "connected", "demo_at": "2030-01-02T16:30:00+05:30"}).json()
    assert r["demo_at"].startswith("2030-01-02T11:00:00")
