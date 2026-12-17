"""OpenRouter client: asks a free model what a company's own website says.

Only model IDs ending in ":free", or OpenRouter's own "openrouter/free" router, are accepted, every request carries a price ceiling of zero, and
there is no second model to fall back to. If the free model cannot answer, the run stops.

The answer is a claim, not a fact. app/services/verify.py checks it against the page text
before anything is saved. Contact details are not requested from the model at all.

Not yet run against the real API.
"""
import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import ProviderAccessError, QuotaExhausted
from app.adapters.web.fetch import Site

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "extract.md"
MAX_CHARS_PER_PAGE = 5_000
FREE_SUFFIX = ":free"
FREE_ROUTER = "openrouter/free"  # OpenRouter's router that picks among free models only
# USD per million tokens. OpenRouter will not route a request to anything more expensive than this.
MAX_PRICE = {"prompt": 0, "completion": 0}
MAX_TOKENS = 2_000  # free models often think before they answer
# OpenRouter allows 20 requests a minute to free models. This keeps us at 15.
SECONDS_BETWEEN_CALLS = 4.0


def is_free(model: str) -> bool:
    if model == FREE_ROUTER:
        return True
    return model.endswith(FREE_SUFFIX) and len(model) > len(FREE_SUFFIX) and "," not in model


def _refuse(status: int) -> None:
    if status == 429:
        raise QuotaExhausted("OpenRouter's free request limit has been reached. It resets by itself; try again later.")
    if status == 402:
        raise QuotaExhausted("OpenRouter says this request would need credits. Nothing will be bought; the run has stopped.")
    if status in (401, 403):
        raise ProviderAccessError(f"OpenRouter returned {status}. Check the API key.")
    if status == 404:
        raise ProviderAccessError("OpenRouter has no free endpoint for this model right now. No paid model will be used instead.")
    if status in (502, 503):
        raise QuotaExhausted("The free model is unavailable right now. The run has stopped; no other model will be tried. Try again later.")
    if status >= 500 or status == 408:
        raise RetryableAdapterError(f"OpenRouter returned {status}")
    if status >= 400:
        raise AdapterError(f"OpenRouter returned {status}. Check that OPENROUTER_MODEL exists and supports structured output.")


class Claim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    is_logistics_company: bool
    company_name: str | None
    business_type: Literal["Forwarder", "CHA", "NVOCC", "3PL", "Courier"] | None
    business_type_quote: str | None
    address: str | None


def _schema() -> dict:
    schema = Claim.model_json_schema()
    schema["additionalProperties"] = False
    return schema


class OpenRouterExtractor:
    def __init__(
        self,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
        pause: float = SECONDS_BETWEEN_CALLS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not api_key:
            raise ProviderAccessError("OPENROUTER_API_KEY is not set")
        if not is_free(model):
            raise ProviderAccessError("OPENROUTER_MODEL must be openrouter/free or a single model ID ending in :free. Paid models are not allowed.")
        self._key, self._model = api_key, model
        self._client = client or httpx.AsyncClient(timeout=120.0)
        self._pause, self._sleep, self._last = pause, sleep, None

    async def extract(self, site: Site) -> Claim:
        if self._last is not None:
            await self._sleep(max(0.0, self._last + self._pause - time.monotonic()))
        self._last = time.monotonic()
        pages = [{"url": p.url, "text": p.text[:MAX_CHARS_PER_PAGE]} for p in site.pages]
        body = {
            "model": self._model,
            "temperature": 0,
            "max_tokens": MAX_TOKENS,
            "messages": [
                {"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
                {"role": "user", "content": json.dumps({"website_text": pages}, ensure_ascii=False)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "company_facts", "strict": True, "schema": _schema()},
            },
            "provider": {"require_parameters": True, "max_price": MAX_PRICE},
        }
        try:
            response = await self._client.post(ENDPOINT, json=body, headers={"Authorization": f"Bearer {self._key}"})
        except httpx.TransportError as exc:
            raise RetryableAdapterError(f"OpenRouter request failed: {type(exc).__name__}") from None
        _refuse(response.status_code)
        try:
            data: Any = response.json()
            error = data.get("error")
        except (ValueError, AttributeError):
            raise AdapterError("OpenRouter returned an answer that is not in the expected format") from None
        if error:  # OpenRouter can report an upstream failure inside a 200 response
            code = error.get("code") if isinstance(error, dict) else None
            _refuse(code if isinstance(code, int) and code >= 400 else 503)
        usage = data.get("usage")
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if cost:
            raise ProviderAccessError(f"OpenRouter reported a cost of {cost} for a request that should be free. The run has stopped.")
        try:
            return Claim.model_validate_json(data["choices"][0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError, ValidationError):
            raise AdapterError("OpenRouter returned an answer that is not in the expected format") from None

    async def aclose(self) -> None:
        await self._client.aclose()
