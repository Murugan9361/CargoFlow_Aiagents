from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from cargoflow_shared.llm import ClaudeClient, LLMError, MockLLMClient, get_llm_client


class JobSummary(BaseModel):
    mode: str
    containers: int


async def test_mock_returns_validated_model() -> None:
    llm = MockLLMClient({"JobSummary": {"mode": "FCL", "containers": 3}})
    assert await llm.complete_json(system="s", user="u", schema=JobSummary) == JobSummary(mode="FCL", containers=3)


async def test_mock_rejects_wrong_shape() -> None:
    llm = MockLLMClient({"JobSummary": {"mode": "LCL"}})
    with pytest.raises(LLMError):
        await llm.complete_json(system="s", user="u", schema=JobSummary)


def test_default_mode_is_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_MODE", raising=False)
    assert isinstance(get_llm_client(), MockLLMClient)


def _client(stop_reason: str, content: list[Any]) -> ClaudeClient:
    async def create(**kwargs: Any) -> Any:
        assert kwargs["tool_choice"] == {"type": "auto"}
        return SimpleNamespace(stop_reason=stop_reason, content=content)

    return ClaudeClient("test-model", client=SimpleNamespace(messages=SimpleNamespace(create=create)))


async def test_live_client_parses_tool_call() -> None:
    block = SimpleNamespace(type="tool_use", name="submit_result", input={"mode": "FCL", "containers": 2})
    result = await _client("tool_use", [block]).complete_json(system="s", user="u", schema=JobSummary)
    assert result.containers == 2


@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens", "refusal"])
async def test_live_client_rejects_non_tool_replies(stop_reason: str) -> None:
    with pytest.raises(LLMError):
        await _client(stop_reason, []).complete_json(system="s", user="u", schema=JobSummary)
