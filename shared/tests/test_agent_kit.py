import json
import logging
from typing import Any

import pytest
from cargoflow_shared.agent_kit import AgentReply
from cargoflow_shared.agent_kit.guards import contains_price, detect_triggers
from tests.kit_helpers import KEY, Rig, data, names


class FakeRedis:
    """Only what EventBus.publish needs."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, str]]] = []

    async def xadd(self, stream: str, fields: dict[str, str]) -> bytes:
        self.sent.append((stream, fields))
        return b"1-0"

    def events(self) -> list[dict[str, Any]]:
        return [json.loads(f["event"]) for _, f in self.sent]


@pytest.fixture
def research() -> Rig:
    return Rig("research", redis=FakeRedis())


# ---- mock mode and keys -------------------------------------------------------------------------


def test_every_agent_starts_in_mock_mode_and_says_so(research: Rig) -> None:
    s = research.client.get("/agent/settings").json()
    assert s["llm_mode"] == "mock" and s["llm_mode_note"] == "no key, running in mock mode"
    assert (
        s["provider"] == "anthropic" and s["use_shared_key"] is False and s["pricing_mode"] == "handoff_only"
    )
    ev = research.say(research.session(), "Find freight forwarders in Tuticorin")
    assert data(ev, "started")["mock"] is True
    assert "[mock]" in data(ev, "result")["summary"]


def test_key_is_write_only_and_never_comes_back(research: Rig, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    research.put_key()
    research.replies.append({"summary": "done"})
    texts = [
        research.client.get(p).text
        for p in ("/agent/secret", "/agent/settings", "/agent/audit", "/agent/context")
    ]
    texts.append(research.client.post("/agent/secret/test").text)
    texts.append(research.client.put("/agent/secret", json={"api_key": KEY}).text)
    texts.append(research.client.post("/agent/secret/rotate", json={"api_key": KEY + "x"}).text)
    sid = research.session()
    texts.append(json.dumps(research.say(sid, "hello")))
    texts.append(research.client.get(f"/chat/sessions/{sid}").text)
    texts.append(research.client.get("/agent/context/preview").text)
    for text in texts:
        assert KEY not in text and "SECRETSECRET" not in text
    assert "SECRETSECRET" not in caplog.text
    secret = research.client.get("/agent/secret").json()["agent"]
    assert secret == {
        "configured": True,
        "last4": "234x",
        "provider": "anthropic",
        "rotated_at": secret["rotated_at"],
    }


def test_key_is_stored_encrypted(research: Rig) -> None:
    research.put_key()
    from sqlalchemy import text

    with research.engine.connect() as conn:
        stored = conn.execute(text("select ciphertext, last4 from agent_secrets")).one()
    assert "SECRETSECRET" not in stored[0] and stored[1] == "1234"
    assert research.box.decrypt(stored[0]) == KEY


def test_a_rejected_key_is_not_echoed_in_the_error(research: Rig) -> None:
    bad = "sk-short"
    response = research.client.put("/agent/secret", json={"api_key": bad})
    assert response.status_code == 422 and bad not in response.text
    response = research.client.put("/agent/secret", json={"api_key": "has space inside its value 123456"})
    assert response.status_code == 422 and "has space" not in response.text


def test_without_a_master_key_a_key_cannot_be_saved() -> None:
    from cargoflow_shared.keystore import SecretBox

    rig = Rig("research", box=SecretBox(None))
    response = rig.client.put("/agent/secret", json={"api_key": KEY})
    assert response.status_code == 503 and "CARGOFLOW_MASTER_KEY" in response.json()["detail"]
    assert rig.client.get("/agent/settings").json()["master_key_configured"] is False


def test_rotate_delete_and_back_to_mock(research: Rig) -> None:
    research.put_key()
    assert research.client.get("/agent/settings").json()["llm_mode"] == "live"
    assert research.client.post("/agent/secret/test").json() == {
        "ok": True,
        "mode": "live",
        "message": "anthropic accepted the key for claude-sonnet-5-5.",
    }
    assert research.client.delete("/agent/secret").json()["agent"]["configured"] is False
    assert research.client.delete("/agent/secret").status_code == 404
    assert research.client.get("/agent/settings").json()["llm_mode"] == "mock"
    assert research.client.post("/agent/secret/test").json()["mode"] == "mock"
    actions = [a["action"] for a in research.client.get("/agent/audit").json()]
    assert "key.delete" in actions and "key.set" in actions


def test_shared_key_is_off_by_default_and_used_only_when_switched_on(research: Rig) -> None:
    assert research.client.put("/agent/secret/shared", json={"api_key": KEY}).status_code == 200
    assert research.client.get("/agent/settings").json()["llm_mode"] == "mock"
    research.client.put("/agent/settings", json={"use_shared_key": True})
    s = research.client.get("/agent/settings").json()
    assert s["llm_mode"] == "live" and s["llm_mode_note"] == "using the shared key"


def test_a_key_for_another_provider_is_not_used(research: Rig) -> None:
    research.put_key()
    research.client.put("/agent/settings", json={"provider": "openai"})
    assert research.client.get("/agent/settings").json()["llm_mode"] == "mock"


# ---- settings and model config -------------------------------------------------------------------


def test_models_come_from_config_and_unknown_ones_are_refused(research: Rig) -> None:
    assert research.client.put("/agent/settings", json={"model": "gpt-made-up"}).status_code == 422
    assert (
        research.client.put("/agent/settings", json={"model": "claude-haiku-5-5"}).json()["model"]
        == "claude-haiku-5-5"
    )
    s = research.client.put("/agent/settings", json={"provider": "openai"}).json()
    assert s["model"] == "gpt-4.1" and s["provider_verified"] is False
    assert research.client.put("/agent/settings", json={"provider": "nope"}).status_code == 422
    assert research.client.put("/agent/settings", json={"surprise": 1}).status_code == 422


def test_edge_modes_can_be_changed_except_escalations() -> None:
    rig = Rig("whatsapp", redis=FakeRedis())
    ok = rig.client.put("/agent/settings", json={"edge_modes": {"whatsapp>calling": "needs_approval"}})
    assert ok.json()["edge_modes"]["whatsapp>calling"] == "needs_approval"
    assert (
        rig.client.put(
            "/agent/settings", json={"edge_modes": {"whatsapp>handoff": "needs_approval"}}
        ).status_code
        == 422
    )
    assert (
        rig.client.put("/agent/settings", json={"edge_modes": {"whatsapp>closing": "auto"}}).status_code
        == 422
    )


def test_daily_token_cap_pauses_the_agent_and_alerts(research: Rig) -> None:
    research.put_key()
    research.client.put("/agent/settings", json={"daily_token_cap": 100})
    research.replies += [{"summary": "one"}, {"summary": "two"}]
    sid = research.session()
    first = research.say(sid, "first request")
    assert "paused" in names(first)
    second = research.say(sid, "second request")
    assert names(second) == ["error", "done"] and "paused" in data(second, "error")["message"]
    assert research.client.get("/agent/settings").json()["paused"] is True
    alerts = [e for e in research.kit.redis.events() if e["type"] == "agent.alert"]
    assert alerts and alerts[0]["payload"]["agent"] == "research"
    research.client.put("/agent/settings", json={"paused": False, "daily_token_cap": None})
    assert names(research.say(sid, "third request"))[-2:] == ["result", "done"]


def test_a_switched_off_agent_refuses_chat(research: Rig) -> None:
    research.client.put("/agent/settings", json={"enabled": False})
    ev = research.say(research.session(), "hello")
    assert "switched off" in data(ev, "error")["message"]


# ---- the rules enforced in code ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,trigger",
    [
        ("what is the price per container?", "asks_price"),
        ("can I get a demo", "asks_demo"),
        ("send me the contract", "asks_contract"),
        ("let me talk to a human", "asks_person"),
        ("this is terrible service", "upset"),
        ("விலை என்ன?", "asks_price"),
    ],
)
def test_hand_over_triggers(text: str, trigger: str) -> None:
    assert trigger in detect_triggers(text)


def test_ordinary_cargo_talk_triggers_nothing() -> None:
    assert detect_triggers("We ship garments from Tiruppur to Dubai every month") == []


def test_prices_are_detected_in_nested_replies() -> None:
    assert contains_price({"cards": [{"body": "only ₹ 5,000 per container"}]})
    assert contains_price("Rs. 40000") and contains_price("$120")
    assert not contains_price("5 containers a month, 20 ft")


def test_price_request_hands_over_at_once_without_calling_the_model() -> None:
    rig = Rig("whatsapp", redis=FakeRedis())
    rig.put_key()
    ev = rig.say(rig.session(), "how much for 2 containers?")
    result = data(ev, "result")
    assert result["summary"] == "Handoff to salesperson" and result["handover_required"] is True
    assert rig.providers and not rig.providers[0].calls
    sent = data(ev, "handoff")
    assert (sent["to"], sent["kind"], sent["trigger"], sent["mode"], sent["status"]) == (
        "handoff",
        "escalation",
        "asks_price",
        "auto",
        "sent",
    )


def test_an_agent_without_an_escalation_edge_flags_the_human_but_passes_nothing(research: Rig) -> None:
    ev = research.say(research.session(), "give me a quote")
    assert data(ev, "result")["handover_required"] is True
    assert "handoff" not in names(ev) and research.kit.redis.sent == []


def test_a_price_in_a_model_answer_is_replaced(research: Rig) -> None:
    research.put_key()
    research.replies.append({"summary": "We charge ₹5,000 per container", "cards": []})
    result = data(research.say(research.session(), "tell me about shipping"), "result")
    assert result["summary"] == "Handoff to salesperson" and "5,000" not in json.dumps(result)


def test_two_unanswered_questions_in_a_row_hand_over() -> None:
    rig = Rig("whatsapp", redis=FakeRedis())
    rig.put_key()
    rig.replies += [
        {"summary": "I do not know", "answerable": False},
        {"summary": "Still not sure", "answerable": False},
    ]
    sid = rig.session()
    first = data(rig.say(sid, "do you handle live animals?"), "result")
    assert first["handover_required"] is False
    ev = rig.say(sid, "and reptiles?")
    assert (
        data(ev, "result")["trigger"] == "cannot_answer_twice" and data(ev, "handoff")["kind"] == "escalation"
    )


def test_an_answered_question_resets_the_unanswered_count() -> None:
    rig = Rig("whatsapp", redis=FakeRedis())
    rig.put_key()
    rig.replies += [
        {"summary": "?", "answerable": False},
        {"summary": "yes we do"},
        {"summary": "?", "answerable": False},
    ]
    sid = rig.session()
    for text in ("a question", "another question", "a third question"):
        assert data(rig.say(sid, text), "result")["handover_required"] is False


def test_the_model_cannot_name_a_connection_the_agent_does_not_have(research: Rig) -> None:
    research.put_key()
    research.replies.append({"summary": "Send to WhatsApp", "suggested_next": "whatsapp"})
    ev = research.say(research.session(), "list some companies")
    assert data(ev, "result")["suggested_next"] is None and "handoff" not in names(ev)
    assert research.kit.redis.sent == []


def test_a_route_outside_the_flow_is_rejected_over_http(research: Rig) -> None:
    sid = research.session()
    response = research.client.post(f"/chat/sessions/{sid}/handoff", json={"to": "whatsapp", "reason": "x"})
    assert response.status_code == 422
    body = response.json()
    assert (
        body["code"] == "route_not_allowed"
        and body["allowed"] == ["outreach"]
        and "cannot pass a lead" in body["detail"]
    )
    assert research.client.get("/outbox").json() == []


def test_analytics_is_read_only() -> None:
    rig = Rig("analytics", redis=FakeRedis())
    sid = rig.session()
    assert (
        rig.client.post(f"/chat/sessions/{sid}/handoff", json={"to": "handoff", "reason": "x"}).status_code
        == 422
    )
    assert rig.client.get("/agent/flow").json()["outgoing"] == []


# ---- scoring routes ---------------------------------------------------------------------------------


@pytest.mark.parametrize("score,target", [(75, "handoff"), (70, "handoff"), (69, "nurture"), (40, "nurture")])
def test_scores_go_to_the_right_agent(score: int, target: str) -> None:
    rig = Rig("qualifier", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": f"Scored {score}", "score": score, "suggested_next": target})
    ev = rig.say(rig.session(), "paste of a whatsapp conversation")
    sent = data(ev, "handoff")
    assert (sent["to"], sent["status"], sent["payload"]["score"]) == (target, "sent", score)
    [published] = rig.kit.redis.events()
    assert published["type"] == "lead.handoff" and published["payload"]["to"] == target
    assert (
        published["payload"]["handoff_id"] == sent["id"]
        and published["correlation_id"] == sent["correlation_id"]
    )


def test_the_wrong_target_for_a_score_is_rejected() -> None:
    rig = Rig("qualifier", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": "Scored 55", "score": 55, "suggested_next": "handoff"})
    ev = rig.say(rig.session(), "conversation")
    assert "route_rejected" in names(ev) and rig.kit.redis.sent == []


def test_below_40_goes_to_the_long_nurture_track_and_never_to_handoff() -> None:
    rig = Rig("qualifier", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": "Scored 20", "score": 20, "suggested_next": "nurture"})
    assert "handoff" in names(rig.say(rig.session(), "conversation"))
    rig.replies.append({"summary": "Scored 20", "score": 20, "suggested_next": "handoff"})
    assert "route_rejected" in names(rig.say(rig.session(), "conversation"))


def test_nurture_reply_goes_back_to_the_qualifier() -> None:
    rig = Rig("nurture", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": "Lead replied, re-score", "suggested_next": "qualifier"})
    sent = data(rig.say(rig.session(), "they replied"), "handoff")
    assert (sent["from"], sent["to"], sent["kind"]) == ("nurture", "qualifier", "normal")


# ---- approval modes ---------------------------------------------------------------------------------


def test_ad_to_whatsapp_waits_for_a_person_then_goes() -> None:
    rig = Rig("ad", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": "Poster ready", "suggested_next": "whatsapp"})
    ev = rig.say(rig.session(), "Garment export poster for Tiruppur exporters")
    pending = data(ev, "approval_required")
    assert pending["status"] == "pending_approval" and rig.kit.redis.sent == []
    approved = rig.client.post(f"/agent/handoffs/{pending['id']}/approve").json()
    assert approved["status"] == "sent" and approved["decided_by"] == "owner" and len(rig.kit.redis.sent) == 1
    assert rig.client.post(f"/agent/handoffs/{pending['id']}/approve").status_code == 409


def test_a_rejected_pass_is_never_sent() -> None:
    rig = Rig("closing", redis=FakeRedis())
    rig.put_key()
    rig.replies.append({"summary": "Proposal drafted", "suggested_next": "salesperson"})
    pending = data(rig.say(rig.session(), "Draft a proposal for this lead"), "approval_required")
    assert rig.client.post(f"/agent/handoffs/{pending['id']}/reject").json()["status"] == "rejected"
    assert rig.kit.redis.sent == []
    assert [o["status"] for o in rig.client.get("/outbox").json()] == ["rejected"]


def test_switching_a_mode_in_settings_changes_the_behaviour() -> None:
    rig = Rig("research", redis=FakeRedis())
    rig.put_key()
    rig.client.put("/agent/settings", json={"edge_modes": {"research>outreach": "needs_approval"}})
    rig.replies.append({"summary": "20 companies", "suggested_next": "outreach"})
    assert "approval_required" in names(rig.say(rig.session(), "Find 20 freight forwarders in Tuticorin"))


def test_a_failed_publish_is_kept_and_retried_without_blocking_the_sender() -> None:
    rig = Rig("research", redis=None)
    rig.put_key()
    rig.replies.append({"summary": "20 companies", "suggested_next": "outreach"})
    ev = rig.say(rig.session(), "Find 20 freight forwarders")
    assert data(ev, "handoff")["status"] == "pending_delivery" and names(ev)[-1] == "done"
    rig.kit._redis = redis = FakeRedis()
    import asyncio

    assert asyncio.run(rig.kit.flush_undelivered()) == 1
    assert len(redis.sent) == 1 and rig.client.get("/outbox").json()[0]["status"] == "sent"


# ---- context ---------------------------------------------------------------------------------------


def test_starter_context_is_a_published_draft_to_review(research: Rig) -> None:
    c = research.client.get("/agent/context").json()
    assert c["starter_not_reviewed"] is True and c["published"]["version"] == 1
    assert c["published"]["content"]["knowledge_files"] == ["cargoflow_kb.md"]
    assert "pricing_mode = handoff_only" in c["locked_rules"]


def test_prompt_lists_the_allowed_next_agents_from_the_flow_file() -> None:
    text = Rig("qualifier").client.get("/agent/context/preview").json()["system"]
    assert (
        "Handoff Agent (`handoff`): score 70+" in text and "Nurture Agent (`nurture`): score below 70" in text
    )
    assert "Business type" in text or "business type (max 20)" in text
    assert "pricing_mode = handoff_only" in text and "answer only from the knowledge base" in text
    assert "Locked rules" in text


@pytest.mark.parametrize("agent", ["whatsapp", "calling"])
def test_voice_and_whatsapp_prompts_carry_the_ai_disclosure_line(agent: str) -> None:
    text = Rig(agent).client.get("/agent/context/preview").json()["system"]
    assert "Hello, I am CargoFlow's AI assistant." in text


@pytest.mark.parametrize(
    "agent",
    [
        "research",
        "ad",
        "outreach",
        "whatsapp",
        "calling",
        "qualifier",
        "handoff",
        "nurture",
        "closing",
        "analytics",
    ],
)
def test_every_agent_has_a_complete_starter_context(agent: str) -> None:
    rig = Rig(agent)
    view = rig.client.get("/agent/context").json()
    text = rig.client.get("/agent/context/preview").json()["system"]
    assert view["starter_not_reviewed"] and view["published"]["content"]["starter"] is True
    for needle in ("cargo", "handoff_only", "knowledge base", "Hand over to a human", "AI assistant", "{{"):
        assert (needle in text) is (needle != "{{"), needle


def test_draft_publish_and_rollback_are_versioned_and_audited(research: Rig) -> None:
    c = research.client
    assert c.post("/agent/context/publish").status_code == 409
    d = c.put(
        "/agent/context/draft",
        json={"system_prompt": "You are the research agent. Version two.", "note": "v2"},
    ).json()
    assert d["draft"]["version"] == 2 and d["published"]["version"] == 1
    sid = research.session(use_draft=True)
    research.put_key()
    research.replies.append({"summary": "ok"})
    ev = research.say(sid, "test the draft")
    assert (
        data(ev, "started")["context_version"] == 2
        and "Version two" in research.providers[0].calls[0]["system"]
    )
    assert c.post("/agent/context/publish").json()["published"]["version"] == 2
    rolled = c.post("/agent/context/rollback", json={"version": 1}).json()
    assert (
        rolled["published"]["version"] == 3
        and "Version two" not in rolled["published"]["content"]["system_prompt"]
    )
    assert [v["status"] for v in rolled["versions"]] == ["published", "archived", "archived"]
    actions = [a["action"] for a in c.get("/agent/audit").json()]
    assert {"context.draft", "context.publish", "context.rollback"} <= set(actions)
    assert c.post("/agent/context/rollback", json={"version": 99}).status_code == 404


def test_context_validation(research: Rig) -> None:
    c = research.client
    assert c.put("/agent/context/draft", json={"allowed_tools": ["rm_rf"]}).status_code == 422
    assert c.put("/agent/context/draft", json={"knowledge_files": ["../../etc/passwd"]}).status_code == 422
    assert c.put("/agent/context/draft", json={"system_prompt": ""}).status_code == 422
    assert c.delete("/agent/context/draft").status_code == 404


# ---- providers ------------------------------------------------------------------------------------


def test_reply_schema_validates_the_score_range() -> None:
    with pytest.raises(ValueError):
        AgentReply(summary="x", score=101)


def test_an_unanswerable_reply_is_not_passed_on(research: Rig) -> None:
    research.put_key()
    research.replies.append({"summary": "no data", "answerable": False, "suggested_next": "outreach"})
    ev = research.say(research.session(), "list companies")
    assert "handoff" not in names(ev) and research.kit.redis.sent == []


# ---- actions: chat that does real work --------------------------------------------------------------


def with_action(agent: str = "research") -> tuple[Rig, list[dict]]:
    from pydantic import BaseModel

    from cargoflow_shared.agent_kit import Action, ActionError

    class Args(BaseModel):
        city: str | None = None

    calls: list[dict] = []

    async def handler(args: dict) -> dict:
        calls.append(args)
        if args.get("city") == "Atlantis":
            raise ActionError("Atlantis is not a supported city.")
        return {"message": f"Run #7 started for {args.get('city')}."}

    rig = Rig(agent, redis=FakeRedis())
    rig.kit.spec.actions = [Action("start_run", "Start a run", handler, Args, refreshes=["research"])]
    rig.put_key()
    return rig, calls


def test_an_action_runs_and_its_real_result_is_added_to_the_reply() -> None:
    rig, calls = with_action()
    rig.replies.append({"summary": "Starting the run", "action": {"name": "start_run", "args": {"city": "Chennai"}}})
    ev = rig.say(rig.session(), "research tech companies in Chennai")
    assert calls == [{"city": "Chennai"}]
    action = data(ev, "action")
    assert action["ok"] is True and action["refreshes"] == ["research"] and "Run #7" in action["message"]
    assert names(ev).index("result") < names(ev).index("action")
    cards = data(ev, "result")["cards"]
    assert cards[-1]["title"] == "Done: start_run" and "Run #7" in cards[-1]["body"]


def test_the_prompt_lists_the_actions_and_never_lets_the_model_invent_results() -> None:
    rig, _ = with_action()
    text = rig.client.get("/agent/context/preview").json()["system"]
    assert "Actions you can run" in text and "`start_run`" in text and "Never describe a result you did not get" in text


def test_a_failed_action_says_so_plainly() -> None:
    rig, _ = with_action()
    rig.replies.append({"summary": "Starting", "action": {"name": "start_run", "args": {"city": "Atlantis"}}})
    action = data(rig.say(rig.session(), "research Atlantis"), "action")
    assert action["ok"] is False and action["message"] == "Atlantis is not a supported city."


def test_an_unknown_action_is_refused_without_running_anything() -> None:
    rig, calls = with_action()
    rig.replies.append({"summary": "Deleting", "action": {"name": "delete_everything", "args": {}}})
    action = data(rig.say(rig.session(), "do it"), "action")
    assert action["ok"] is False and "no action called delete_everything" in action["message"] and calls == []


def test_bad_action_arguments_are_refused() -> None:
    rig, calls = with_action()
    rig.replies.append({"summary": "Go", "action": {"name": "start_run", "args": {"city": ["x"]}}})
    assert data(rig.say(rig.session(), "go"), "action")["ok"] is False and calls == []


# ---- work items: drafts, scores and briefs from chat --------------------------------------------------


def with_work_actions(agent: str) -> Rig:
    from pydantic import BaseModel

    from cargoflow_shared.agent_kit import draft_action, prepare_handoff_action, score_lead_action

    class Draft(BaseModel):
        lead_id: str | None = None
        message: str

    class Score(BaseModel):
        business_type: int
        contact_role: int
        size: int
        pain: int
        timeline: int
        budget_fit: int

    class Brief(BaseModel):
        summary: str
        owner: str | None = None

    rig = Rig(agent, redis=FakeRedis())
    get = lambda: rig.kit  # noqa: E731
    rig.kit.spec.actions = [
        draft_action(get, name="save_draft", kind="note", description="d", params=Draft, title=lambda a: "t", noun="Note"),
        score_lead_action(get, Score),
        prepare_handoff_action(get, Brief),
    ]
    rig.put_key()
    return rig


def test_a_draft_is_saved_and_waits_for_approval() -> None:
    rig = with_work_actions("outreach")
    rig.replies.append({"summary": "Saving", "action": {"name": "save_draft", "args": {"message": "Hello from CargoFlow"}}})
    action = data(rig.say(rig.session(), "write a note"), "action")
    assert action["ok"] is True and action["refreshes"] == ["work-items"]
    items = rig.client.get("/agent/work-items").json()
    assert len(items) == 1 and items[0]["status"] == "draft"
    done = rig.client.post(f"/agent/work-items/{items[0]['id']}/approve").json()
    assert done["status"] == "approved"
    assert rig.client.post(f"/agent/work-items/{items[0]['id']}/reject").status_code == 409


def test_a_draft_with_a_price_is_refused_and_not_saved() -> None:
    rig = with_work_actions("outreach")
    rig.replies.append({"summary": "Saving", "action": {"name": "save_draft", "args": {"message": "Rate is Rs 5000 per container"}}})
    rig.say(rig.session(), "write")  # the reply guard already stops a price in the model's own output
    assert rig.client.get("/agent/work-items").json() == []
    from cargoflow_shared.agent_kit import ActionError

    with pytest.raises(ActionError):  # and the store refuses one on its own, even if the guard were skipped
        rig.kit.save_work_item("note", "t", {"message": "Rs 5000 per container"})
    assert rig.client.get("/agent/work-items").json() == []


def test_the_score_total_and_route_are_worked_out_by_code_not_the_model() -> None:
    rig = with_work_actions("qualifier")
    # The model claims 10 and a route to closing; the factors add up to 77 so the route must be handoff.
    rig.replies.append({"summary": "Scored", "score": 10, "suggested_next": "closing", "action": {
        "name": "score_lead",
        "args": {"business_type": 18, "contact_role": 20, "size": 12, "pain": 12, "timeline": 15, "budget_fit": 0},
    }})
    result = data(rig.say(rig.session(), "score it"), "result")
    assert result["score"] == 77 and result["suggested_next"] == "handoff"


def test_a_low_score_goes_to_the_long_nurture_track() -> None:
    rig = with_work_actions("qualifier")
    rig.replies.append({"summary": "Scored", "action": {"name": "score_lead", "args": {
        "business_type": 5, "contact_role": 5, "size": 5, "pain": 5, "timeline": 5, "budget_fit": 0}}})
    result = data(rig.say(rig.session(), "score it"), "result")
    assert result["score"] == 25 and result["suggested_next"] == "nurture"


def test_the_handoff_owner_is_never_invented() -> None:
    rig = with_work_actions("handoff")
    rig.replies.append({"summary": "Brief", "action": {"name": "prepare_handoff", "args": {"summary": "Hot lead"}}})
    rig.say(rig.session(), "prepare it")
    assert rig.client.get("/agent/work-items").json()[0]["content"]["owner"] is None


def test_the_handoff_agent_can_be_given_a_work_order_that_mentions_a_demo_or_a_price() -> None:
    rig = Rig("handoff", redis=FakeRedis())
    rig.kit.spec.detect_triggers = False
    rig.put_key()
    rig.replies.append({"summary": "Assigned"})
    ev = rig.say(rig.session(), "Assign this lead, next step is a demo, they asked about the price")
    assert data(ev, "result")["summary"] == "Assigned"
