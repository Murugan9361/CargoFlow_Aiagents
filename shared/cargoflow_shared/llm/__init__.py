"""Shared Claude client: structured JSON output validated by Pydantic.

Written against anthropic==0.34.2, which has tool use but no `messages.parse()`.
JSON is obtained through a single tool whose input schema is the Pydantic schema.
tool_choice is left on "auto" because newer Claude models reject forced tool use.
"""
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, TypeVar

from anthropic import AsyncAnthropic
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)
TOOL_NAME = "submit_result"


class LLMError(Exception):
    pass


class LLMClient(Protocol):
    async def complete_json(self, *, system: str, user: str, schema: type[T]) -> T: ...


class ClaudeClient:
    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        max_tokens: int = 4096,
        client: Any = None,
    ) -> None:
        if not model:
            raise LLMError("CLAUDE_MODEL is not set")
        if client is None and not api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        self.model = model
        self.max_tokens = max_tokens
        self._client = client if client is not None else AsyncAnthropic(api_key=api_key)

    async def complete_json(self, *, system: str, user: str, schema: type[T]) -> T:
        response = await self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=f"{system}\n\nReturn your answer only by calling the {TOOL_NAME} tool, exactly once.",
            messages=[{"role": "user", "content": user}],
            tools=[
                {
                    "name": TOOL_NAME,
                    "description": "Submit the structured result.",
                    "input_schema": schema.model_json_schema(),
                }
            ],
            tool_choice={"type": "auto"},
        )
        if response.stop_reason != "tool_use":
            raise LLMError(f"No structured output (stop_reason={response.stop_reason})")
        calls = [b for b in response.content if b.type == "tool_use" and b.name == TOOL_NAME]
        if len(calls) != 1:
            raise LLMError(f"Expected one {TOOL_NAME} call, got {len(calls)}")
        try:
            return schema.model_validate(calls[0].input)
        except ValidationError as exc:
            raise LLMError(f"Output does not match {schema.__name__}: {exc}") from exc


class MockLLMClient:
    """Returns canned payloads keyed by schema class name. Never touches the network."""

    def __init__(self, responses: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        self.responses = dict(responses or {})

    async def complete_json(self, *, system: str, user: str, schema: type[T]) -> T:
        if schema.__name__ not in self.responses:
            raise LLMError(f"No mock response registered for {schema.__name__}")
        try:
            return schema.model_validate(self.responses[schema.__name__])
        except ValidationError as exc:
            raise LLMError(f"Output does not match {schema.__name__}: {exc}") from exc


def get_llm_client(mock_responses: Mapping[str, Mapping[str, Any]] | None = None) -> LLMClient:
    mode = os.environ.get("LLM_MODE", "mock")
    if mode == "mock":
        return MockLLMClient(mock_responses)
    if mode == "live":
        return ClaudeClient(os.environ.get("CLAUDE_MODEL", ""), os.environ.get("ANTHROPIC_API_KEY"))
    raise LLMError(f"LLM_MODE must be 'mock' or 'live', got {mode!r}")


def load_knowledge_base(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")
