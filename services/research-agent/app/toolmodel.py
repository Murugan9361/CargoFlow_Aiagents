"""A model client with tool calling, for the chat only.

The shared providers answer one structured question. The chat needs the model to *call tools* (functions the
service defines) and to read their results, so this module speaks that part of each vendor's API:

* OpenAI-compatible chat completions (OpenRouter, OpenAI): `tools` as {"type": "function", "function": {...}},
  `tool_choice` "auto", the answer's `tool_calls` (arguments are a JSON-encoded string) and `role: "tool"`
  messages carrying `tool_call_id`. Checked against OpenRouter's tool-calling documentation.
* Anthropic Messages: `tools` with `input_schema`, `tool_use` blocks, and `tool_result` blocks that come first in
  the next user message. Written from the documentation; UNVERIFIED against the live API.

Nothing here decides anything. It sends what the brain gives it and returns what the model answered.
The key is registered with the log redactor and sits only in the Authorization header.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from cargoflow_shared.llm import providers as llm
from cargoflow_shared.logging import redact, register_secret

from app import modelerr
from app.config import ModelSettings

# What the brain keeps (the same for every vendor):
#   {"role": "user", "content": str}
#   {"role": "assistant", "content": str, "calls": [{"id", "name", "args"}]}     <- Turn.message
#   {"role": "tool", "call_id": str, "name": str, "content": str}


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    # None when the model's arguments were not valid JSON or not an object: nothing may run on them.
    args: dict[str, Any] | None
    raw: str = ""


@dataclass(frozen=True)
class Turn:
    text: str
    calls: list[ToolCall]
    usage: llm.Usage
    message: dict[str, Any] = field(default_factory=dict)


def _args(raw: Any) -> dict[str, Any] | None:
    """The arguments of a call as an object, or None if they are not one."""
    if isinstance(raw, dict):
        return raw
    if raw in (None, ""):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _as_message(text: str, calls: list[ToolCall]) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        message["calls"] = [{"id": c.id, "name": c.name, "args": c.args or {}} for c in calls]
    return message


class ChatCompletionsTools:
    """OpenAI-compatible chat completions with tools. OpenRouter and OpenAI differ only in address, label and the
    name of the token limit: OpenRouter documents `max_tokens`, OpenAI `max_completion_tokens`."""

    is_mock = False
    TOKEN_PARAM = {"openrouter": "max_tokens"}

    def __init__(
        self,
        name: str,
        label: str,
        base_url: str,
        model: str,
        api_key: str,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        attempts: int | None = None,
    ) -> None:
        if not api_key:
            raise modelerr.ModelFailure(modelerr.NO_KEY)
        register_secret(api_key)
        self.name, self.label, self.base_url, self.model = name, label, base_url.rstrip("/"), model
        self._key = api_key
        self._client = client or httpx.AsyncClient(timeout=60.0)
        self._sleep, self._attempts = sleep, attempts
        self.token_param = self.TOKEN_PARAM.get(name, "max_completion_tokens")

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """One request under the retry rules of app/modelerr.py: 401, 402 and 403 are never retried, 429 and 5xx are."""
        return await modelerr.post_chat(
            self._client, f"{self.base_url}/chat/completions", self._key, body, label=self.label,
            sleep=self._sleep, attempts=self._attempts,
        )

    async def account(self) -> dict[str, Any] | None:
        """Credits and limits, when the provider reports them: OpenRouter's GET /key (key info). None for any other
        provider or on any failure: this is information for the Test connection button, never a requirement."""
        if self.name != "openrouter":
            return None
        try:
            response = await self._client.get(f"{self.base_url}/key", headers={"Authorization": f"Bearer {self._key}"})
            data = response.json().get("data") if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(data, dict):
            return None
        return {"limit": data.get("limit"), "remaining": data.get("limit_remaining"), "used": data.get("usage"),
                "free_tier": data.get("is_free_tier")}

    @staticmethod
    def wire(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """The brain's messages in the shape of the chat-completions API."""
        out: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "assistant" and message.get("calls"):
                out.append({
                    "role": "assistant",
                    "content": message.get("content") or None,
                    "tool_calls": [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)}}
                        for c in message["calls"]
                    ],
                })
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": message["call_id"], "content": message["content"]})
            else:
                out.append({"role": role, "content": message["content"]})
        return out

    async def turn(
        self, *, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ) -> Turn:
        body: dict[str, Any] = {
            "model": self.model,
            self.token_param: max_tokens,
            "messages": [{"role": "system", "content": system}, *self.wire(messages)],
        }
        if tools:
            body["tools"] = [
                {"type": "function",
                 "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                for t in tools
            ]
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False  # one thing at a time: each result is read before the next step
        data = await self._post(body)
        if isinstance(data.get("error"), dict):  # some providers answer 200 with an error body
            raise modelerr.failure_of_body(data["error"], self.label)
        try:
            message = data["choices"][0]["message"]
            content = message.get("content")
            if isinstance(content, list):  # parts: [{"type": "text", "text": ...}]
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            text = content if isinstance(content, str) else ""
            calls = [
                ToolCall(
                    id=str(c["id"]), name=str(c["function"]["name"]), args=_args(c["function"].get("arguments")),
                    raw=str(c["function"].get("arguments") or "")[:200],
                )
                for c in message.get("tool_calls") or []
            ]
        except (KeyError, IndexError, TypeError, AttributeError):
            raise modelerr.ModelFailure(modelerr.UNREADABLE, label=self.label) from None
        used = data.get("usage") or {}
        usage = llm.Usage(int(used.get("prompt_tokens") or 0), int(used.get("completion_tokens") or 0))
        return Turn(text.strip(), calls, usage, _as_message(text.strip(), calls))

    async def ping(self) -> None:
        await self._post({"model": self.model, self.token_param: 8,
                          "messages": [{"role": "user", "content": "ping"}]})


class AnthropicTools:
    """Anthropic Messages with tools. UNVERIFIED against the live API: written from the tool-use documentation."""

    name, label, is_mock = "anthropic", "Anthropic", False

    def __init__(self, model: str, api_key: str, client: Any = None) -> None:
        if client is None and not api_key:
            raise modelerr.ModelFailure(modelerr.NO_KEY)
        if api_key:
            register_secret(api_key)
        from anthropic import AsyncAnthropic

        self.model = model
        self._client = client if client is not None else AsyncAnthropic(api_key=api_key, max_retries=3)

    @staticmethod
    def wire(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "assistant":
                blocks: list[dict[str, Any]] = [{"type": "text", "text": message["content"]}] if message.get("content") else []
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c.get("args") or {}}
                           for c in message.get("calls") or []]
                out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "..."}]})
            elif role == "tool":
                block = {"type": "tool_result", "tool_use_id": message["call_id"], "content": message["content"]}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)  # all results of one turn go in one user message
                else:
                    out.append({"role": "user", "content": [block]})
            else:
                out.append({"role": role, "content": message["content"]})
        return out

    async def turn(
        self, *, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ) -> Turn:
        args: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": self.wire(messages)}
        if tools:
            args["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
            args["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        try:
            response = await self._client.messages.create(**args)
        except Exception as exc:  # the SDK retries 429 and 5xx itself
            raise modelerr.from_sdk(exc, "Anthropic") from None
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        calls = [ToolCall(id=b.id, name=b.name, args=dict(b.input) if isinstance(b.input, dict) else None)
                 for b in response.content if b.type == "tool_use"]
        usage = llm.Usage(response.usage.input_tokens, response.usage.output_tokens)
        return Turn(text, calls, usage, _as_message(text, calls))

    async def ping(self) -> None:
        try:
            await self._client.messages.create(model=self.model, max_tokens=8, messages=[{"role": "user", "content": "ping"}])
        except Exception as exc:
            raise modelerr.from_sdk(exc, "Anthropic") from None


def build(provider: str, model: str, api_key: str) -> Any:
    """The tool-calling client for the agent's provider. Addresses come from the shared providers."""
    if provider == "anthropic":
        return AnthropicTools(model, api_key)
    for shared in (llm.OpenRouterProvider, llm.OpenAIProvider):
        if shared.name == provider:
            base = ModelSettings.from_env().base_url or shared.base_url
            return ChatCompletionsTools(shared.name, shared.label, base, model, api_key,
                                        attempts=ModelSettings.from_env().attempts)
    raise llm.ProviderError(f"Unknown provider {provider!r}")


def safe(text: str) -> str:
    """A model's words with anything key-like removed, for logs."""
    return redact(text)
