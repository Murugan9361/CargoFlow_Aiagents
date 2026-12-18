import json

import httpx
import pytest
from cargoflow_shared.llm import providers as p
from pydantic import BaseModel


class Out(BaseModel):
    answer: str


def openai_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def no_sleep(_: float) -> None:
    return None


async def test_openai_request_shape_and_usage() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"answer": "hi"}'}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    provider = p.OpenAIProvider(
        "gpt-4.1", "sk-openai-test-key-123456", client=openai_client(handler), sleep=no_sleep
    )
    done = await provider.complete(
        system="sys", messages=[{"role": "user", "content": "q"}], schema=Out, max_tokens=50
    )
    assert done.parsed == Out(answer="hi") and done.usage == p.Usage(7, 3)
    assert seen["auth"] == "Bearer sk-openai-test-key-123456"
    assert (
        seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
        and seen["body"]["model"] == "gpt-4.1"
    )
    assert seen["body"]["response_format"]["type"] == "json_schema" and "sk-openai" not in json.dumps(
        seen["body"]
    )


async def test_openai_retries_429_then_succeeds() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "ok"}'}}]})

    provider = p.OpenAIProvider(
        "gpt-4.1", "sk-openai-test-key-123456", client=openai_client(handler), sleep=no_sleep
    )
    assert (
        await provider.complete(
            system="s", messages=[{"role": "user", "content": "q"}], schema=Out, max_tokens=5
        )
    ).parsed.answer == "ok"
    assert len(calls) == 3


async def test_openai_bad_key_is_an_auth_error_without_the_key() -> None:
    provider = p.OpenAIProvider(
        "gpt-4.1",
        "sk-openai-test-key-123456",
        client=openai_client(lambda r: httpx.Response(401)),
        sleep=no_sleep,
    )
    with pytest.raises(p.ProviderAuthError) as info:
        await provider.ping()
    assert "sk-openai" not in str(info.value)


async def test_openai_gives_up_after_the_attempts() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503)

    provider = p.OpenAIProvider(
        "gpt-4.1", "sk-openai-test-key-123456", client=openai_client(handler), sleep=no_sleep, attempts=3
    )
    with pytest.raises(p.ProviderError, match="HTTP 503"):
        await provider.ping()
    assert len(calls) == 3


class FakeAnthropic:
    class Block:
        type, name = "tool_use", p.TOOL_NAME
        input = {"answer": "claude says hi"}

    class Resp:
        stop_reason = "tool_use"
        usage = type("U", (), {"input_tokens": 11, "output_tokens": 5})()

    def __init__(self) -> None:
        self.resp = self.Resp()
        self.resp.content = [self.Block()]
        self.kwargs: dict = {}
        self.messages = self

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.resp


async def test_anthropic_structured_output_and_usage() -> None:
    fake = FakeAnthropic()
    provider = p.AnthropicProvider("claude-sonnet-5-5", client=fake)
    done = await provider.complete(
        system="sys", messages=[{"role": "user", "content": "q"}], schema=Out, max_tokens=64
    )
    assert done.parsed.answer == "claude says hi" and done.usage == p.Usage(11, 5)
    assert fake.kwargs["model"] == "claude-sonnet-5-5" and fake.kwargs["max_tokens"] == 64


def test_provider_config_is_read_from_the_config_file() -> None:
    assert p.default_provider() == "anthropic" and p.is_verified("anthropic") and not p.is_verified("openai")
    assert p.default_model("anthropic") in p.models_for("anthropic")
    assert (
        p.cost_usd("anthropic", "claude-sonnet-5-5", p.Usage(1000, 1000)) is None
    )  # no verified prices configured


def test_no_key_is_an_auth_error_not_a_crash() -> None:
    with pytest.raises(p.ProviderAuthError):
        p.build_provider("anthropic", "claude-sonnet-5-5", "")
    with pytest.raises(p.ProviderError, match="Unknown provider"):
        p.build_provider("grok", "x", "k")
