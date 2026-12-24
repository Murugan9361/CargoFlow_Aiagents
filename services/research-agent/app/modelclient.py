"""The structured model calls of this service (plain questions, contact reading, local words), under this service's rules.

The shared providers (shared/cargoflow_shared/llm/providers.py) are used by every agent and report only "returned HTTP
402". These subclasses change nothing there: they send the request through app/modelerr.py, so an error is classified
and retried by the same rules as the chat, and they name the token limit the way each provider documents it
(OpenRouter: `max_tokens`; OpenAI: `max_completion_tokens`).
"""

from typing import Any

from cargoflow_shared.llm import providers as llm

from app import modelerr
from app.config import ModelSettings


class _Compatible:
    token_param = "max_completion_tokens"

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.token_param != "max_completion_tokens" and "max_completion_tokens" in body:
            body = {**body, self.token_param: body["max_completion_tokens"]}
            del body["max_completion_tokens"]
        return await modelerr.post_chat(
            self._client, f"{self.base_url}/chat/completions", self._key, body,  # type: ignore[attr-defined]
            label=self.label, sleep=self._sleep, attempts=self._attempts,  # type: ignore[attr-defined]
        )


class ResearchOpenAI(_Compatible, llm.OpenAIProvider):
    pass


class ResearchOpenRouter(_Compatible, llm.OpenRouterProvider):
    token_param = "max_tokens"


def build_provider(provider: str, model: str, api_key: str, **kwargs: Any) -> llm.LLMProvider:
    """The provider the kit uses. Anthropic is the shared one, unchanged."""
    classes = {"openrouter": ResearchOpenRouter, "openai": ResearchOpenAI}
    if provider not in classes:
        return llm.build_provider(provider, model, api_key, **kwargs)
    settings = ModelSettings.from_env()
    built = classes[provider](model, api_key, **{"attempts": settings.attempts, **kwargs})
    if settings.base_url:
        built.base_url = settings.base_url
    return built
