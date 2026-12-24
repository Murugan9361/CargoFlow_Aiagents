"""Part 1: a model provider that answers with an error never leaves the owner with a bare HTTP code.

OpenRouter's own documentation (checked 2026-12-23) says 402 is "insufficient credits" and 401 is an invalid key; it
also says a 402 can come from the in-flight budget when max_tokens is large. So 402 and 401 are never retried,
429 and 5xx are retried a few times, and the request asks for as few tokens as it needs.

Everything is local: a fake model server (httpx.MockTransport), fake search results, fake websites."""
import json
import logging

import httpx
import pytest
from fake_model import KEY, FakeModelServer, call, fail, text
from test_chatbot import bot, orgs, searched  # noqa: F401

from app import modelerr, modelstate, toolmodel
from app.config import ModelSettings
from cargoflow_shared.llm import providers as llm

OPENROUTER = "https://openrouter.test/api/v1"


def tool_client(server: FakeModelServer, waits: list[float], provider: str = "openrouter", label: str = "OpenRouter"):
    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    return toolmodel.ChatCompletionsTools(
        provider, label, OPENROUTER, "test/model", KEY,
        client=httpx.AsyncClient(transport=httpx.MockTransport(server.handler)), sleep=sleep,
    )


async def ask(client, max_tokens: int = 400):
    return await client.turn(system="s", messages=[{"role": "user", "content": "hi"}], tools=[], max_tokens=max_tokens)


# ---- 1. what each status means, in plain words ------------------------------------------------------------


async def test_402_says_no_credits_or_too_large_with_a_next_step_and_is_not_retried(caplog) -> None:
    server, waits = FakeModelServer(fail(402, "Insufficient credits. This request requires more credits.")), []
    with caplog.at_level(logging.WARNING), pytest.raises(modelerr.ModelFailure) as caught:
        await ask(tool_client(server, waits))
    failure = caught.value
    assert failure.kind == "payment_required" and failure.status == 402
    assert "no credits or the request is too large" in str(failure)
    assert "Add credits on the provider, or lower the token limit" in str(failure)
    assert "402" not in str(failure) or "HTTP 402" not in str(failure).split(".")[0]  # never a bare code alone
    assert len(server.requests) == 1 and waits == []  # not retried
    # the provider's own words are logged for diagnosis, and the key is not
    assert "Insufficient credits" in caplog.text and KEY not in caplog.text
    assert "Insufficient credits" in failure.detail


async def test_401_says_the_key_is_invalid_and_is_not_retried() -> None:
    server, waits = FakeModelServer(fail(401, "No auth credentials found")), []
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(tool_client(server, waits))
    assert caught.value.kind == "invalid_key" and "The API key is invalid" in str(caught.value)
    assert len(server.requests) == 1 and waits == []


async def test_403_is_a_refusal_not_a_retry() -> None:
    server, waits = FakeModelServer(fail(403, "moderation")), []
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(tool_client(server, waits))
    assert caught.value.kind == "forbidden" and len(server.requests) == 1


async def test_429_is_retried_with_backoff_then_explained() -> None:
    server, waits = FakeModelServer(*[fail(429)] * 5), []
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(tool_client(server, waits))
    assert caught.value.kind == "rate_limited" and "rate limited" in str(caught.value).lower()
    assert len(server.requests) == ModelSettings().attempts and len(waits) == ModelSettings().attempts - 1
    assert waits == sorted(waits) and waits[0] < waits[-1]  # backs off


async def test_429_with_retry_after_waits_that_long_and_then_succeeds() -> None:
    server, waits = FakeModelServer(fail(429, **{"Retry-After": "7"}), text("hello")), []
    turn = await ask(tool_client(server, waits))
    assert turn.text == "hello" and waits == [7.0]


async def test_the_wait_a_provider_asks_for_is_capped() -> None:
    server, waits = FakeModelServer(fail(429, **{"Retry-After": "3600"}), text("hello")), []
    await ask(tool_client(server, waits))
    assert waits == [ModelSettings().retry_cap_seconds]


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_5xx_is_retried_then_says_the_service_is_down(status) -> None:
    server, waits = FakeModelServer(*[fail(status)] * 5), []
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(tool_client(server, waits))
    assert caught.value.kind == "unavailable" and "The model service is down" in str(caught.value)
    assert len(server.requests) == ModelSettings().attempts


async def test_a_timeout_is_retried_then_says_the_service_is_down() -> None:
    calls_made = []

    def handler(request):
        calls_made.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    client = toolmodel.ChatCompletionsTools(
        "openrouter", "OpenRouter", OPENROUTER, "m", KEY, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=sleep
    )
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(client)
    assert caught.value.kind == "unavailable" and len(calls_made) == ModelSettings().attempts


async def test_an_error_inside_a_200_answer_is_mapped_too() -> None:
    def handler(request):
        return httpx.Response(200, json={"error": {"code": 402, "message": "Insufficient credits"}})

    client = toolmodel.ChatCompletionsTools(
        "openrouter", "OpenRouter", OPENROUTER, "m", KEY, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(modelerr.ModelFailure) as caught:
        await ask(client)
    assert caught.value.kind == "payment_required"


async def test_the_structured_provider_maps_the_same_way() -> None:
    """The shared provider used for contact extraction and for plain questions."""
    from app import modelclient

    def handler(request):
        return httpx.Response(402, json={"error": {"code": 402, "message": "Insufficient credits"}})

    provider = modelclient.build_provider(
        "openrouter", "m", KEY, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(modelerr.ModelFailure) as caught:
        await provider.ping()
    assert caught.value.kind == "payment_required"


# ---- 2. the request asks for what it needs ------------------------------------------------------------------


def test_the_token_limit_for_a_chat_turn_is_small_and_comes_from_config(monkeypatch) -> None:
    assert ModelSettings().max_tokens <= 500  # a few hundred: parsing a request does not need thousands
    monkeypatch.setenv("MODEL_MAX_TOKENS", "123")
    assert ModelSettings.from_env().max_tokens == 123


async def test_openrouter_gets_max_tokens_which_its_docs_list_and_openai_gets_max_completion_tokens() -> None:
    server, waits = FakeModelServer(text("a"), text("b")), []
    await ask(tool_client(server, waits, "openrouter"), 321)
    await ask(tool_client(server, waits, "openai", "OpenAI"), 321)
    openrouter, openai = server.requests
    assert openrouter["max_tokens"] == 321 and "max_completion_tokens" not in openrouter
    assert openai["max_completion_tokens"] == 321 and "max_tokens" not in openai


def test_the_model_base_url_can_be_set_in_config(monkeypatch) -> None:
    assert ModelSettings().base_url == ""
    monkeypatch.setenv("MODEL_BASE_URL", "https://proxy.example/v1/")
    assert ModelSettings.from_env().base_url == "https://proxy.example/v1"


def test_the_chat_asks_for_the_configured_number_of_tokens(bot) -> None:
    searched(bot)
    bot.model.script = [call("show_run", run_id=1), text("Run 1 has 3 organisations.")]
    bot.say("tell me roughly how that search went")
    assert bot.model.requests and {r["max_tokens"] for r in bot.model.requests} == {ModelSettings.from_env().max_tokens}
    assert all("max_completion_tokens" not in r for r in bot.model.requests)


FREE_FORM = "tell me roughly how that search went"


def model_fails(bot, status=402, message="Insufficient credits"):
    """A finished search, then a free-form question the model must answer and cannot."""
    searched(bot, "find 2 colleges in Madurai", orgs("college", 2, area="Madurai", tag="xx"))
    bot.model.script = [fail(status, message)]
    return bot.say(FREE_FORM)


# ---- 3. the chat: a plain message, and basic mode ----------------------------------------------------------------


def test_a_402_in_the_chat_is_explained_not_retried_and_offers_buttons(bot) -> None:
    modelstate.clear()
    said = model_fails(bot)
    assert "no credits or the request is too large" in said.text and "Add credits on the provider" in said.text
    assert "HTTP 402" not in said.text
    assert "basic mode" in said.text.lower() and "cannot answer free-form questions" in said.text
    assert len(bot.model.requests) == 1  # not retried
    assert said.buttons  # something to press next


def test_a_search_typed_plainly_still_runs_in_basic_mode_after_the_model_failed(bot) -> None:
    modelstate.clear()
    model_fails(bot)
    bot.world.offer(*orgs("hospital", 3))
    said = bot.say("collect the information about the chennai hospital")
    assert "The AI model is unavailable (no credits), so I am running in basic mode" in said.text
    assert "code-only extraction" in said.text and "cannot answer free-form questions" in said.text
    run = bot.runs()[-1]
    assert (run.query["what"], run.query["city"]) == ("hospitals", "Chennai")
    assert len(bot.model.requests) == 1  # the model was not asked again
    rows = bot.snap(run.id)["rows"]
    assert len(rows) == 3 and all(r["verified"] for r in rows)  # Verify ran on the sites' own pages
    stored = run.report["model"]  # the state and the message are saved with the run
    assert stored["state"] == "unavailable" and stored["kind"] == "payment_required"
    assert "no credits" in stored["message"]
    assert "contact extraction by the model" in stored["needs_model"]


def test_a_typo_is_mended_and_the_corrected_spelling_is_in_the_title(bot) -> None:
    modelstate.clear()
    model_fails(bot)
    bot.world.offer(*orgs("hospital", 3))
    said = bot.say("collect the information about the chennai hostipal")
    run = bot.runs()[-1]
    assert run.query["what"] == "hospitals" and run.query["city"] == "Chennai"
    snap = bot.snap(run.id)
    assert snap["query"]["title"] == "Hospitals in Chennai"
    assert snap["query"]["corrected"] == [{"typed": "hostipal", "used": "hospitals"}]
    assert "hostipal" in said.text and "hospitals" in said.text


@pytest.mark.parametrize(
    "words,what,city",
    [
        ("collect the information about the chennai hospital", "hospitals", "Chennai"),
        ("find 10 colleges in Coimbatore", "colleges", "Coimbatore"),
        ("find 10 collages in Coimbatore", "colleges", "Coimbatore"),
        ("get me the details of hospitals in Madurai", "hospitals", "Madurai"),
        ("hostipal in chennai", "hospital", "Chennai"),
    ],
)
def test_plain_requests_are_read_by_code_with_no_model_call(bot, words, what, city) -> None:
    bot.world.offer(*orgs("hospital", 2))
    bot.say(words)
    run = bot.runs()[-1]
    assert (run.query["what"], run.query["city"]) == (what, city)
    assert bot.model.requests == []


def test_when_the_model_comes_back_the_chat_offers_to_recheck_with_it(bot) -> None:
    modelstate.clear()
    model_fails(bot)
    bot.world.offer(*orgs("hospital", 3))
    bot.say("find 3 hospitals in Chennai")
    assert "Re-check with the model" not in bot.last().buttons  # still unavailable
    modelstate.clear()  # a good call or the Test connection button
    again = bot.say("show ready")
    assert "Re-check with the model" in again.buttons
    bot.say("Re-check with the model")
    run = bot.runs()[-1]
    assert bot.world.passes == [(run.id, "fresh")]  # every organisation is read again, now with the model
    assert "model" not in (bot.runs()[-1].report or {})  # the run no longer needs the model


def test_the_basic_mode_state_clears_itself_after_a_while(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(modelstate, "_now", lambda: now[0])
    modelstate.record(modelerr.ModelFailure("payment_required", "no credits"))
    assert modelstate.unavailable()["kind"] == "payment_required"
    now[0] += ModelSettings().retry_after_seconds + 1
    assert modelstate.unavailable() is None  # the next message tries the model again


def test_a_good_model_answer_clears_the_state(bot) -> None:
    modelstate.record(modelerr.ModelFailure("unavailable", "down"))
    searched(bot)
    bot.model.script = [call("show_run", run_id=1), text("Run 1 has 3 organisations.")]
    bot.say("tell me roughly how that search went")
    assert modelstate.unavailable() is None


# ---- 4. Test connection ------------------------------------------------------------------------------------------


def test_the_test_button_shows_credits_and_limits_when_the_provider_reports_them(bot) -> None:
    bot.model.script = [text("pong")]
    bot.model.account = {"label": "sk-or-v1-abc", "limit": 5.0, "limit_remaining": 1.25, "usage": 3.75, "is_free_tier": False}
    result = bot.client.post("/agent/secret/test").json()
    assert result["ok"] is True and result["mode"] == "live"
    assert result["credits"] == {"limit": 5.0, "remaining": 1.25, "used": 3.75, "free_tier": False}
    assert result["max_tokens"] == ModelSettings.from_env().max_tokens
    assert "/key" in bot.model.gets[0] and KEY not in json.dumps(result)


def test_the_test_button_explains_a_402_in_plain_words(bot) -> None:
    bot.model.script = [fail(402, "Insufficient credits")]
    result = bot.client.post("/agent/secret/test").json()
    assert result["ok"] is False and result["kind"] == "payment_required"
    assert "no credits or the request is too large" in result["message"]
    assert modelstate.unavailable()["kind"] == "payment_required"
    bot.model.script = [text("pong")]
    assert bot.client.post("/agent/secret/test").json()["ok"] is True
    assert modelstate.unavailable() is None  # a good test clears basic mode


def test_the_test_button_does_not_fail_when_the_provider_has_no_credit_endpoint(bot) -> None:
    bot.model.script = [text("pong")]
    bot.model.account = None  # 404 on /key
    result = bot.client.post("/agent/secret/test").json()
    assert result["ok"] is True and result.get("credits") is None
