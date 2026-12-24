"""One small OpenAI caller for the copy and poster generators.

Rate limits are retried with a growing wait (1s, 2s, 4s). A content-policy refusal is never retried
with the same prompt. The key goes only into the request header: it is not logged, and no error
message holds it.
"""
import logging
import time
from typing import Any

import httpx

from app import config

log = logging.getLogger(__name__)
BASE = "https://api.openai.com/v1"
BACKOFF = (1, 2, 4)
# Tests replace these: a fake transport so nothing is sent, and a sleep that does not wait.
transport: httpx.BaseTransport | None = None
sleep = time.sleep


class OpenAIError(Exception):
    """A failure with a message that is safe to show the user."""


class RateLimited(OpenAIError):
    pass


class PolicyRejected(OpenAIError):
    pass


def _error_parts(response: httpx.Response) -> tuple[str, str]:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return "", ""
    return str(error.get("code") or error.get("type") or ""), str(error.get("message") or "")


def _is_policy(code: str, message: str) -> bool:
    text = f"{code} {message}".lower()
    return any(w in text for w in ("content_policy", "moderation_blocked", "safety system", "safety_violation"))


def post(path: str, body: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
    key = config.openai_key()
    if key is None:
        raise OpenAIError("OPENAI_API_KEY is not set")
    for attempt in range(len(BACKOFF) + 1):
        try:
            with httpx.Client(transport=transport, timeout=httpx.Timeout(timeout, connect=10.0)) as client:
                response = client.post(f"{BASE}{path}", json=body, headers={"Authorization": f"Bearer {key}"})
        except httpx.TransportError as exc:
            raise OpenAIError(f"Could not reach OpenAI ({type(exc).__name__}). Try again in a moment.") from None
        if response.status_code < 400:
            return response.json()
        code, message = _error_parts(response)
        if response.status_code == 429 and not any(w in code for w in ("quota", "credit")):
            if attempt < len(BACKOFF):
                log.warning("OpenAI rate limit, retrying in %ss", BACKOFF[attempt])
                sleep(BACKOFF[attempt])
                continue
            raise RateLimited("OpenAI is busy right now (rate limit). Please wait a minute and try again.")
        if _is_policy(code, message):
            raise PolicyRejected("OpenAI refused this request because of its content policy. Change the wording and try again.")
        if response.status_code in (401, 403):
            raise OpenAIError("OpenAI did not accept the API key, or the key has no access to this model.")
        if response.status_code == 429:
            raise OpenAIError("The OpenAI account has no credit left for this model. Add credit at platform.openai.com/settings/organization/billing.")
        log.error("OpenAI error: HTTP %s %s", response.status_code, code)
        raise OpenAIError(f"OpenAI could not do this (HTTP {response.status_code}{', ' + code if code else ''}).")
    raise RateLimited("OpenAI is busy right now (rate limit). Please wait a minute and try again.")
