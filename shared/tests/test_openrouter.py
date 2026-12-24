"""The shared OpenRouter provider (Outreach and every agent that uses it): official request format, the configured
base URL and model, plain error messages, the retry rules, and the key never leaking.

Written from OpenRouter's documentation (chat completions, API errors, authentication) and run against a fake
transport only. UNVERIFIED against a real key: no real call is made here."""

import json
import logging

import httpx
import pytest
from cargoflow_shared.llm import errors, providers as p
from pydantic import BaseModel

KEY = "sk-or-v1-0123456789abcdefghijklmnopqrstuvwxyz-secret"


class Out(BaseModel):
    answer: str


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class Clock:
    """Records the waits instead of sleeping."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def good() -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "hi"}'}}],
                                     "usage": {"prompt_tokens": 7, "completion_tokens": 3}})


def provider(handler, clock: Clock | None = None, model: str = "anthropic/claude-sonnet-5.5", attempts: int = 3):
    return p.OpenRouterProvider(model, KEY, client=client(handler), sleep=clock or Clock(), attempts=attempts)


async def ask(prov: p.OpenRouterProvider, max_tokens: int = 600):
    return await prov.complete(system="sys", messages=[{"role": "user", "content": "q"}], schema=Out,
                               max_tokens=max_tokens)


async def test_request_uses_the_official_format_and_the_configured_model_and_limit(monkeypatch) -> None:
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setenv("OPENROUTER_APP_URL", "https://cargoflow.example")
    monkeypatch.setenv("OPENROUTER_APP_TITLE", "CargoFlow")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(url=str(request.url), headers=dict(request.headers), body=json.loads(request.content))
        return good()

    done = await ask(provider(handler, model="anthropic/claude-haiku-4.5"), max_tokens=321)
    assert done.parsed == Out(answer="hi") and done.usage == p.Usage(7, 3)
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["headers"]["authorization"] == f"Bearer {KEY}"
    assert seen["headers"]["http-referer"] == "https://cargoflow.example"
    assert seen["headers"]["x-openrouter-title"] == "CargoFlow"
    body = seen["body"]
    assert body["model"] == "anthropic/claude-haiku-4.5" and body["max_tokens"] == 321 and "max_completion_tokens" not in body
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["name"] == "Out"
    assert KEY not in json.dumps(body)  # the key is only ever in the Authorization header


async def test_the_base_url_comes_from_configuration(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://proxy.test/v1/")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return good()

    await ask(provider(handler))
    assert seen == ["https://proxy.test/v1/chat/completions"]


async def test_no_attribution_headers_unless_configured(monkeypatch) -> None:
    for name in ("OPENROUTER_APP_URL", "OPENROUTER_APP_TITLE", "OPENROUTER_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return good()

    await ask(provider(handler))
    assert "http-referer" not in seen and "x-openrouter-title" not in seen


async def test_401_says_the_key_is_invalid_and_is_never_retried() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401, json={"error": {"code": 401, "message": "No auth credentials found"}})

    clock = Clock()
    with pytest.raises(errors.ModelFailure) as error:
        await ask(provider(handler, clock))
    assert error.value.kind == errors.BAD_KEY and str(error.value) == "The API key is invalid. Check the key in the agent settings."
    assert len(calls) == 1 and clock.waits == []


async def test_402_says_no_credits_or_too_large_and_is_never_retried() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(402, json={"error": {"code": 402, "message": "Insufficient credits"}})

    with pytest.raises(errors.ModelFailure) as error:
        await ask(provider(handler))
    assert error.value.kind == errors.PAYMENT and "no credits or the request is too large" in str(error.value)
    assert len(calls) == 1


async def test_429_is_retried_with_the_providers_wait_and_then_succeeds() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "4"}, json={"error": {"code": 429, "message": "slow"}}),
               good()]
    clock = Clock()
    done = await ask(provider(lambda r: answers.pop(0), clock))
    assert done.parsed.answer == "hi" and clock.waits == [4.0]


async def test_429_for_good_gives_a_plain_message_with_the_wait_and_no_bare_code() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"code": 429, "message": "slow"}})

    clock = Clock()
    with pytest.raises(errors.ModelFailure) as error:
        await ask(provider(handler, clock, attempts=3))
    text = str(error.value)
    assert error.value.kind == errors.RATE and len(calls) == 3 and clock.waits == [20.0, 20.0]  # capped
    assert "rate limited" in text and "about 30 seconds" in text and "HTTP" not in text and "429" not in text


async def test_5xx_and_dropped_connections_say_the_model_service_is_down_after_retries() -> None:
    for status in (500, 502, 503):
        calls = []

        def handler(request: httpx.Request, status=status) -> httpx.Response:
            calls.append(1)
            return httpx.Response(status, json={"error": {"code": status, "message": "upstream"}})

        with pytest.raises(errors.ModelFailure) as error:
            await ask(provider(handler))
        assert str(error.value) == "The model service is down. Nothing was lost; try again in a few minutes."
        assert len(calls) == 3, status

    def dropped(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with pytest.raises(errors.ModelFailure) as error:
        await ask(provider(dropped))
    assert error.value.kind == errors.DOWN and "model service is down" in str(error.value)


async def test_an_error_inside_a_200_answer_is_still_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": 402, "message": "Insufficient credits"}})

    with pytest.raises(errors.ModelFailure) as error:
        await ask(provider(handler))
    assert error.value.kind == errors.PAYMENT


async def test_the_key_is_never_in_a_message_or_the_log(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # A provider that echoes the credential back in its error text.
        return httpx.Response(401, json={"error": {"code": 401, "message": f"Invalid key {KEY}"}})

    with caplog.at_level(logging.DEBUG), pytest.raises(errors.ModelFailure) as error:
        await ask(provider(handler))
    assert KEY not in str(error.value) and KEY not in error.value.detail
    assert KEY not in caplog.text and KEY not in repr(error.value)


async def test_account_reports_credits_and_never_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/key") and request.headers["authorization"] == f"Bearer {KEY}"
        return httpx.Response(200, json={"data": {"limit": 10, "limit_remaining": 7.5, "usage": 2.5, "is_free_tier": False}})

    assert await provider(handler).account() == {"limit": 10, "remaining": 7.5, "used": 2.5, "free_tier": False}
    assert await provider(lambda r: httpx.Response(500, text="x")).account() is None


def test_openrouter_is_built_by_name_with_the_configured_model() -> None:
    built = p.build_provider("openrouter", "anthropic/claude-sonnet-5.5", KEY)
    assert isinstance(built, p.OpenRouterProvider) and built.model == "anthropic/claude-sonnet-5.5"
