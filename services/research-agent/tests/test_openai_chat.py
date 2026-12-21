"""OpenAI in the chat, tested against a fake transport. Nothing here reaches the network."""

import json

import httpx
import pytest

from cargoflow_shared.agent_kit.schemas import AgentReply

from app import ai
from app.brief import websites_in
from app.kit import order_reply, read_order


def rules(said, schema):
    return read_order(said[-1], schema)


KEY = "sk-test-not-a-real-key-000000000000"


def reader(answer=None, *, status=200, used_up=False, seen=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"error": {"message": f"bad {KEY}"}})
        body = {"choices": [{"message": {"content": json.dumps(answer)}}]}
        return httpx.Response(200, json=body | {"usage": {"prompt_tokens": 7, "completion_tokens": 3}})

    return ai.OpenAIReader(
        KEY, order_reply=order_reply, rules=rules, websites=websites_in,
        used_up=used_up, transport=httpx.MockTransport(handle),
    )  # fmt: skip


async def ask(provider, *texts):
    messages = [{"role": "user", "content": t} for t in texts]
    return await provider.complete(system="SECRET KNOWLEDGE", messages=messages, schema=AgentReply, max_tokens=2048)


async def test_a_loosely_worded_request_becomes_a_search() -> None:
    seen: list = []
    done = await ask(
        reader({"intent": "search", "what": "colleges", "city": "Chennai"}, seen=seen),
        "I need places where students study around Chennai",
    )
    assert done.parsed.action.name == "start_run"
    assert done.parsed.action.args == {"what": "colleges", "city": "Chennai"}
    assert done.usage.input_tokens == 7
    assert "SECRET KNOWLEDGE" not in json.dumps(seen)


async def test_only_the_owners_messages_are_sent() -> None:
    seen: list = []
    provider = reader({"intent": "other"}, seen=seen)
    await provider.complete(
        system="x",
        messages=[{"role": "assistant", "content": "info@company.example"}, {"role": "user", "content": "hi"}],
        schema=AgentReply,
        max_tokens=100,
    )
    assert [m["role"] for m in seen[0]["messages"]] == ["system", "user"]


async def test_a_city_or_website_the_owner_did_not_type_is_dropped() -> None:
    done = await ask(reader({"intent": "search", "what": "hotels", "city": "Mumbai"}), "find me somewhere to stay")
    assert done.parsed.action is None
    assert "Which Indian city" in done.parsed.summary


@pytest.mark.parametrize("advice", ["Try http://made-up.example", "Mail info@made-up.example", "Call 98765 43210"])
async def test_advice_with_a_contact_or_link_is_not_shown(advice) -> None:
    done = await ask(reader({"intent": "help", "answer": advice}), "how do I search?")
    assert "made-up" not in done.parsed.summary and "98765" not in done.parsed.summary


async def test_advice_is_labelled_unverified() -> None:
    done = await ask(reader({"intent": "help", "answer": "Name the kind and the city."}), "how do I search?")
    assert done.parsed.summary.startswith("AI advice, not verified:")


@pytest.mark.parametrize(
    ("status", "words"), [(429, "usage limit was reached"), (401, "rejected the key"), (500, "HTTP 500")]
)
async def test_errors_fall_back_to_the_rules_without_showing_the_key(status, words, caplog) -> None:
    done = await ask(reader(status=status), "find hotels in Chennai")
    assert words in done.parsed.summary and "fixed rules" in done.parsed.summary
    assert done.parsed.action.args["what"] == "hotels"
    assert KEY not in done.parsed.summary + caplog.text


async def test_an_answer_of_the_wrong_shape_falls_back() -> None:
    done = await ask(reader({"intent": "nonsense"}), "find hotels in Chennai")
    assert "fixed rules" in done.parsed.summary


async def test_past_the_daily_limit_no_call_is_made() -> None:
    seen: list = []
    done = await ask(reader(used_up=True, seen=seen), "find hotels in Chennai")
    assert not seen and "limit is used up" in done.parsed.summary


def test_the_kit_uses_openai_only_when_a_key_is_set(engine, monkeypatch) -> None:
    from sqlalchemy.orm import Session

    from app.db import Base
    from app.handoff import ResearchKit
    from app.kit import spec

    kit = ResearchKit(spec, Base, engine=engine, order_reply=order_reply, websites=websites_in)
    with Session(engine) as s:
        assert kit.make_provider(s).is_mock
        assert kit.settings_view(s)["llm_mode"] == "mock"
        monkeypatch.setenv("OPENAI_API_KEY", KEY)
        assert kit.make_provider(s).is_mock  # a key alone is not approval to spend
        monkeypatch.setenv("OPENAI_ENABLED", "true")
        assert kit.make_provider(s).name == "openai"
        view = kit.settings_view(s)
        assert view["llm_mode"] == "live" and "OpenAI" in view["llm_mode_note"]
        assert KEY not in json.dumps(view, default=str)


async def test_the_newest_message_is_marked() -> None:
    seen: list = []
    await ask(reader({"intent": "other"}, seen=seen), "find colleges in Chennai", "find hotels in Pune")
    sent = seen[0]["messages"][-1]["content"]
    assert sent.index("colleges") < sent.index("LATEST message:") < sent.index("hotels")
