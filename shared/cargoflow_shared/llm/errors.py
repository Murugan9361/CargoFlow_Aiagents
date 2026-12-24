"""Shared by every agent that talks to an OpenAI-compatible provider (OpenRouter). What a model provider's error means, said in plain words, and when a call may be tried again.

Checked against OpenRouter's error documentation on 2026-12-23: 400 bad request, 401 invalid credentials, 402
"your account or API key has insufficient credits", 403 forbidden (permissions, guardrail, moderation), 408 timed out,
429 rate limited, 502 the chosen model is down, 503 no provider available. An error can also arrive inside a 200 answer.
A 402 can also mean one request's estimated cost (its max_tokens) is over a budget although the balance is positive:
that is why the request asks for as few tokens as it needs (each agent's settings).

Rules: 401, 402 and 403 are never retried (asking again cannot help). 429, 408 and 5xx and a dropped connection are
retried a few times with a growing wait (a Retry-After header is obeyed up to a cap). The provider's own error message
is logged, with the key removed, so the cause can be diagnosed. Nothing here ever holds the key.
"""

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from cargoflow_shared.llm.providers import ProviderAuthError, ProviderError
from cargoflow_shared.logging import redact

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryRules:
    """How often a call is tried and the longest wait between two tries. From the environment, never hard-coded."""

    attempts: int = 3
    retry_cap_seconds: float = 20.0

    @classmethod
    def from_env(cls) -> "RetryRules":
        def number(name: str, default: float) -> float:
            try:
                value = float(os.environ.get(name, default))
            except ValueError:
                return default
            return value if value > 0 else default

        return cls(attempts=int(number("MODEL_ATTEMPTS", cls.attempts)),
                   retry_cap_seconds=number("MODEL_RETRY_CAP_SECONDS", cls.retry_cap_seconds))

PAYMENT = "payment_required"
BAD_KEY = "invalid_key"
FORBIDDEN = "forbidden"
RATE = "rate_limited"
DOWN = "unavailable"
BAD_REQUEST = "bad_request"
NO_KEY = "no_key"
UNREADABLE = "unreadable"
OTHER = "other"

# Failures that make the model unavailable for a while: the chat goes to basic mode instead of trying it every time.
LASTING = (PAYMENT, BAD_KEY, NO_KEY, FORBIDDEN, DOWN)
RETRYABLE = (RATE, DOWN)


def classify(status: int | None) -> str:
    if status is None:
        return DOWN
    if status == 402:
        return PAYMENT
    if status == 401:
        return BAD_KEY
    if status == 403:
        return FORBIDDEN
    if status == 429:
        return RATE
    if status in (408, 409, 425) or status >= 500:
        return DOWN
    if status == 400 or status == 404 or status == 413 or status == 422:
        return BAD_REQUEST
    return OTHER


def plain(kind: str, label: str = "The model provider", *, retries: int = 0, detail: str = "",
          wait: float | None = None) -> str:
    """The sentence the owner reads: what happened and what to do next. Never a bare HTTP code."""
    if kind == PAYMENT:
        return ("The model account has no credits or the request is too large. "
                "Add credits on the provider, or lower the token limit.")
    if kind == BAD_KEY:
        return "The API key is invalid. Check the key in the agent settings."
    if kind == NO_KEY:
        return "No API key is set for this agent. Add one in the agent settings."
    if kind == FORBIDDEN:
        return (f"{label} refused the request: the key has no access to this model, or the content was blocked. "
                "Check the key and the model in the agent settings.")
    if kind == RATE:
        tried = f" (it was tried {retries + 1} times)" if retries else ""
        when = f"about {max(1, round(wait))} seconds" if wait else "about a minute"
        return f"The model is rate limited{tried}: the provider asked us to slow down. Wait {when} and send the message again."
    if kind == DOWN:
        return "The model service is down. Nothing was lost; try again in a few minutes."
    if kind == BAD_REQUEST:
        extra = f" ({detail})" if detail else ""
        return f"{label} rejected the request{extra}. Check the model name in the agent settings."
    if kind == UNREADABLE:
        return "The model's answer could not be read. Try again."
    return f"The model could not be used{': ' + detail if detail else ''}."


class ModelFailure(ProviderError):
    """A model call failed. `str()` is the plain message; `detail` is the provider's own words (key removed)."""

    def __init__(self, kind: str, message: str | None = None, *, status: int | None = None, detail: str = "",
                 retry_after: float | None = None, label: str = "The model provider") -> None:
        self.kind, self.status, self.detail, self.retry_after = kind, status, detail, retry_after
        super().__init__(message or plain(kind, label, detail=detail))

    @property
    def message(self) -> str:
        return str(self)

    @property
    def lasting(self) -> bool:
        return self.kind in LASTING


def provider_detail(response: httpx.Response) -> str:
    """The provider's own error message, short and with any key removed, for the log and the run record."""
    try:
        body = response.json()
    except ValueError:
        return redact(response.text[:200])
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or ""
        meta = error.get("metadata")
        if isinstance(meta, dict) and meta.get("reason"):
            message = f"{message} ({meta['reason']})"
        return redact(str(message)[:200])
    return redact(str(error or body)[:200])


def retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:  # an HTTP date: not used, the normal backoff applies
        return None


def failure_of(response: httpx.Response, label: str, *, tries: int = 1) -> ModelFailure:
    kind = classify(response.status_code)
    detail = provider_detail(response)
    wait = retry_after(response)
    return ModelFailure(kind, plain(kind, label, retries=tries - 1, detail=detail, wait=wait), status=response.status_code,
                        detail=detail, retry_after=wait, label=label)


def failure_of_body(error: dict[str, Any], label: str) -> ModelFailure:
    """An error that arrived inside a 200 answer: {"error": {"code": 402, "message": "..."}}."""
    code = error.get("code")
    status = code if isinstance(code, int) else None
    kind = classify(status) if status else OTHER
    detail = redact(str(error.get("message") or "")[:200])
    return ModelFailure(kind, plain(kind, label, detail=detail), status=status, detail=detail, label=label)


_STATUS = re.compile(r"\bHTTP (\d{3})\b")


def from_exception(exc: BaseException, label: str = "The model provider") -> ModelFailure:
    """Any provider error as a ModelFailure. Older messages that say "returned HTTP 402" are mapped by their code."""
    if isinstance(exc, ModelFailure):
        return exc
    text = str(exc)
    if isinstance(exc, ProviderAuthError):
        return ModelFailure(BAD_KEY)
    if found := _STATUS.search(text):
        status = int(found.group(1))
        return ModelFailure(classify(status), status=status, detail=redact(text[:200]), label=label)
    if "could not be reached" in text or "timed out" in text.lower():
        return ModelFailure(DOWN)
    return ModelFailure(OTHER, plain(OTHER, label, detail=redact(text[:160])), detail=redact(text[:200]))


def from_sdk(exc: BaseException, label: str) -> ModelFailure:
    """An error from a vendor SDK (it carries `status_code`)."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        kind = classify(status)
        return ModelFailure(kind, plain(kind, label), status=status, detail=redact(type(exc).__name__), label=label)
    return ModelFailure(DOWN, detail=type(exc).__name__)


async def post_chat(
    client: httpx.AsyncClient, url: str, key: str, body: dict[str, Any], *, label: str,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, attempts: int | None = None,
    settings: RetryRules | None = None, extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """POST one chat-completions request under the retry rules above. Returns the JSON answer or raises ModelFailure."""
    settings = settings or RetryRules.from_env()
    tries = attempts or settings.attempts
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", **(extra_headers or {})}
    for attempt in range(tries):
        response: httpx.Response | None = None
        try:
            response = await client.post(url, json=body, headers=headers)
        except httpx.TransportError as exc:
            failure = ModelFailure(DOWN, detail=type(exc).__name__, label=label)
        else:
            if response.status_code < 400:
                try:
                    return dict(response.json())
                except ValueError:
                    raise ModelFailure(UNREADABLE, label=label) from None
            failure = failure_of(response, label, tries=attempt + 1)
        # The provider's own words go to the log (the key is removed by redact), so a 402 can be diagnosed.
        log.warning("model provider %s answered %s: %s", label, failure.status or "no answer", failure.detail or failure.kind)
        if failure.kind not in RETRYABLE or attempt == tries - 1:
            raise failure
        wait = failure.retry_after if failure.retry_after is not None else 0.5 * 2**attempt
        await sleep(min(wait, settings.retry_cap_seconds))
    raise ModelFailure(DOWN, label=label)  # unreachable: the loop returns or raises


def to_json(failure: ModelFailure) -> dict[str, Any]:
    return {"kind": failure.kind, "status": failure.status, "message": str(failure), "detail": failure.detail}
