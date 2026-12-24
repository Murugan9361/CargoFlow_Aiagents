"""One interface over LLM vendors, with token usage for the spend cap.

Anthropic is implemented fully. OpenAI is UNVERIFIED: written from the public chat-completions
API shape and tested only against a fake transport, never against a real key.
Model names come from shared/config/llm_models.json, never from code.
"""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol, TypeVar

import httpx
from anthropic import AsyncAnthropic
from pydantic import BaseModel, ValidationError

from cargoflow_shared.llm import LLMError
from cargoflow_shared.logging import redact, register_secret
from cargoflow_shared.paths import shared_file

T = TypeVar("T", bound=BaseModel)
TOOL_NAME = "submit_result"
Message = Mapping[str, str]  # {"role": "user" | "assistant", "content": "..."}


class ProviderError(LLMError):
    """A vendor call failed. The text is safe to show: it never holds a key."""


class ProviderAuthError(ProviderError):
    pass


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Completion:
    parsed: Any
    usage: Usage


class LLMProvider(Protocol):
    name: str
    model: str
    is_mock: bool

    async def complete(
        self, *, system: str, messages: Sequence[Message], schema: type[T], max_tokens: int
    ) -> Completion: ...

    async def ping(self) -> None: ...


# ---- config ---------------------------------------------------------------------------------


@lru_cache
def llm_config() -> dict[str, Any]:
    return json.loads(shared_file("config", "llm_models.json").read_text("utf-8"))


def providers() -> list[str]:
    return list(llm_config()["providers"])


def default_provider() -> str:
    return str(llm_config()["default_provider"])


def models_for(provider: str) -> list[str]:
    return list(llm_config()["providers"][provider]["models"])


def default_model(provider: str) -> str:
    return str(llm_config()["providers"][provider]["default_model"])


def label_of(provider: str) -> str:
    """The name the page shows for a provider."""
    return {"anthropic": "Anthropic", "openai": "OpenAI", "openrouter": "OpenRouter"}.get(provider, provider)


def is_verified(provider: str) -> bool:
    return bool(llm_config()["providers"][provider].get("verified"))


def cost_usd(provider: str, model: str, usage: Usage) -> float | None:
    """None when no price is configured for the model."""
    price = llm_config()["providers"][provider]["models"].get(model, {}).get("price_per_mtok_usd")
    if not price:
        return None
    return (usage.input_tokens * price["input"] + usage.output_tokens * price["output"]) / 1_000_000


# ---- providers --------------------------------------------------------------------------------


def _validate(schema: type[T], data: Any) -> T:  # noqa: UP047
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise ProviderError(f"The model's answer does not match {schema.__name__}") from exc


class AnthropicProvider:
    name = "anthropic"
    is_mock = False

    def __init__(self, model: str, api_key: str | None = None, client: Any = None) -> None:
        if client is None and not api_key:
            raise ProviderAuthError("No Anthropic key is set")
        if api_key:
            register_secret(api_key)
        self.model = model
        self._client = client if client is not None else AsyncAnthropic(api_key=api_key, max_retries=3)

    async def complete(
        self, *, system: str, messages: Sequence[Message], schema: type[T], max_tokens: int
    ) -> Completion:
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=f"{system}\n\nReturn your answer only by calling the {TOOL_NAME} tool, exactly once.",
                messages=[dict(m) for m in messages],
                tools=[
                    {
                        "name": TOOL_NAME,
                        "description": "Submit the structured result.",
                        "input_schema": schema.model_json_schema(),
                    }
                ],
                tool_choice={"type": "auto"},
            )
        except Exception as exc:  # the SDK retries 429/5xx itself, with backoff
            raise _vendor_error("Anthropic", exc) from None
        calls = [b for b in response.content if b.type == "tool_use" and b.name == TOOL_NAME]
        if response.stop_reason != "tool_use" or len(calls) != 1:
            raise ProviderError(f"No structured answer (stop_reason={response.stop_reason})")
        usage = Usage(response.usage.input_tokens, response.usage.output_tokens)
        return Completion(_validate(schema, calls[0].input), usage)

    async def ping(self) -> None:
        try:
            await self._client.messages.create(
                model=self.model, max_tokens=8, messages=[{"role": "user", "content": "ping"}]
            )
        except Exception as exc:
            raise _vendor_error("Anthropic", exc) from None


class OpenAIProvider:
    """UNVERIFIED against the real API. Uses httpx directly: the openai SDK is not installed."""

    name = "openai"
    is_mock = False
    base_url = "https://api.openai.com/v1"
    label = "OpenAI"

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        attempts: int = 4,
    ) -> None:
        if not api_key:
            raise ProviderAuthError(f"No {self.label} key is set")
        register_secret(api_key)
        self.model = model
        self._key = api_key
        self._client = client or httpx.AsyncClient(timeout=60.0)
        self._sleep = sleep
        self._attempts = attempts

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        for attempt in range(self._attempts):
            try:
                response = await self._client.post(
                    f"{self.base_url}/chat/completions", json=body, headers=headers
                )
            except httpx.TransportError:
                response = None
            retryable = response is None or response.status_code == 429 or response.status_code >= 500
            if retryable and attempt < self._attempts - 1:
                await self._sleep(0.5 * 2**attempt)
                continue
            if response is None:
                raise ProviderError(f"{self.label} could not be reached")
            if response.status_code in (401, 403):
                raise ProviderAuthError(f"{self.label} rejected the key")
            if response.status_code >= 400:
                raise ProviderError(f"{self.label} returned HTTP {response.status_code}")
            return dict(response.json())
        raise ProviderError(f"{self.label} could not be reached")

    async def complete(
        self, *, system: str, messages: Sequence[Message], schema: type[T], max_tokens: int
    ) -> Completion:
        data = await self._post(
            {
                "model": self.model,
                "max_completion_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, *[dict(m) for m in messages]],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                        "strict": False,
                    },
                },
            }
        )
        try:
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise ProviderError(f"{self.label} returned no JSON answer") from None
        usage = data.get("usage") or {}
        return Completion(
            _validate(schema, parsed), Usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        )

    async def ping(self) -> None:
        await self._post(
            {
                "model": self.model,
                "max_completion_tokens": 8,
                "messages": [{"role": "user", "content": "ping"}],
            }
        )


class OpenRouterProvider(OpenAIProvider):
    """OpenRouter's chat completions API (https://openrouter.ai/api/v1/chat/completions, Bearer key, model ids such as
    "anthropic/claude-sonnet-5.5"). Written from OpenRouter's official docs (read 2026-12-23) and tested against a fake
    transport only: UNVERIFIED against a real key.

    Differences from the OpenAI class: the token limit is `max_tokens` (the parameter its request schema lists), the
    optional attribution headers come from the environment, and every error is classified in plain words with the
    retry rules in cargoflow_shared.llm.errors (401 and 402 are never retried, 429 and 5xx are). The base URL can be
    changed with OPENROUTER_BASE_URL."""

    name = "openrouter"
    base_url = "https://openrouter.ai/api/v1"
    label = "OpenRouter"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        override = os.environ.get("OPENROUTER_BASE_URL", "").strip().rstrip("/")
        if override:
            self.base_url = override

    def _attribution(self) -> dict[str, str]:
        """Optional. HTTP-Referer is the app's address and X-OpenRouter-Title its name (X-Title is still accepted)."""
        out = {}
        if referer := os.environ.get("OPENROUTER_APP_URL", "").strip():
            out["HTTP-Referer"] = referer
        if title := os.environ.get("OPENROUTER_APP_TITLE", "").strip():
            out["X-OpenRouter-Title"] = title
        return out

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        from cargoflow_shared.llm import errors

        body = dict(body)
        if "max_completion_tokens" in body:
            body["max_tokens"] = body.pop("max_completion_tokens")
        data = await errors.post_chat(
            self._client, f"{self.base_url}/chat/completions", self._key, body, label=self.label,
            sleep=self._sleep, attempts=self._attempts, extra_headers=self._attribution(),
        )
        if isinstance(data.get("error"), dict):  # an error can arrive inside a 200 answer
            raise errors.failure_of_body(data["error"], self.label)
        return data

    async def account(self) -> dict[str, Any] | None:
        """The key's credit information (GET /key), when OpenRouter reports it, else None. Never raises."""
        try:
            response = await self._client.get(
                f"{self.base_url}/key", headers={"Authorization": f"Bearer {self._key}", **self._attribution()}
            )
            info = response.json().get("data") if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(info, dict):
            return None
        return {"limit": info.get("limit"), "remaining": info.get("limit_remaining"), "used": info.get("usage"),
                "free_tier": info.get("is_free_tier")}


class MockProvider:
    """No network. `responder` builds the answer for a schema from the last user message."""

    name = "mock"
    model = "mock"
    is_mock = True

    def __init__(self, responder: Callable[[str, type[BaseModel]], Mapping[str, Any]]) -> None:
        self._responder = responder

    async def complete(
        self, *, system: str, messages: Sequence[Message], schema: type[T], max_tokens: int
    ) -> Completion:
        last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        words = len(last.split())
        return Completion(_validate(schema, self._responder(last, schema)), Usage(words, words))

    async def ping(self) -> None:
        return None


def build_provider(provider: str, model: str, api_key: str, **kwargs: Any) -> LLMProvider:
    if provider == "anthropic":
        return AnthropicProvider(model, api_key, **kwargs)
    if provider == "openai":
        return OpenAIProvider(model, api_key, **kwargs)
    if provider == "openrouter":
        return OpenRouterProvider(model, api_key, **kwargs)
    raise ProviderError(f"Unknown provider {provider!r}")


def _vendor_error(vendor: str, exc: Exception) -> ProviderError:
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return ProviderAuthError(f"{vendor} rejected the key")
    detail = f"HTTP {status}" if status else type(exc).__name__
    return ProviderError(redact(f"{vendor} call failed ({detail})"))
