"""Whether the model can be used right now, remembered for a few minutes.

A model that answers 402 (no credits), 401 (bad key) or is down will not answer the next message either, and every
try costs the owner a wait. So after such a failure the chat works in basic mode: fixed rules read plain requests, Discover
and Verify use code-only extraction, and anything that needs the model says so. After `retry_after_seconds`, or when
a call or the Test connection button succeeds, the model is used again.

The service runs as one process, so this is kept in memory; every run also stores the state it started in.
"""

import time
from collections.abc import Callable
from typing import Any

from app import modelerr
from app.config import ModelSettings

_state: dict[str, Any] | None = None
_now: Callable[[], float] = time.monotonic

REASON = {
    modelerr.PAYMENT: "no credits",
    modelerr.BAD_KEY: "the API key is invalid",
    modelerr.NO_KEY: "no API key is set",
    modelerr.FORBIDDEN: "the provider refused the key",
    modelerr.DOWN: "the model service is down",
}
NEEDS_MODEL = ["contact extraction by the model", "reading local-language words for the search", "free-form questions"]
TAIL = "Results use code-only extraction and I cannot answer free-form questions."


def record(failure: modelerr.ModelFailure) -> None:
    """Remember a failure that will last. A rate limit or a bad request is not a reason to stop using the model."""
    global _state
    if failure.lasting:
        _state = {"state": "unavailable", "kind": failure.kind, "message": str(failure), "detail": failure.detail,
                  "status": failure.status, "at": _now()}


def clear() -> None:
    global _state
    _state = None


def unavailable() -> dict[str, Any] | None:
    global _state
    if _state is not None and _now() - _state["at"] > ModelSettings.from_env().retry_after_seconds:
        _state = None
    return dict(_state) if _state else None


def reason() -> str:
    state = unavailable()
    return REASON.get(state["kind"], "it cannot be reached") if state else ""


def basic_note() -> str:
    """The one sentence the chat says when it works without the model."""
    return f"The AI model is unavailable ({reason()}), so I am running in basic mode. {TAIL}"


BANNER = {
    modelerr.BAD_KEY: "The model key is invalid. Running in basic mode.",
    modelerr.NO_KEY: "No model key is set. Running in basic mode.",
    modelerr.PAYMENT: "The model has no credits. Running in basic mode.",
    modelerr.FORBIDDEN: "The model provider refused the key. Running in basic mode.",
    modelerr.DOWN: "The model service is down. Running in basic mode.",
}
ALLOWED = "Approval still works: a contact is checked by code from the organisation's own website."


def banner() -> dict[str, Any] | None:
    """What the page shows while the model cannot be used: one sentence, and what still works. None when it can be used."""
    state = unavailable()
    if state is None:
        return None
    return {"state": "unavailable", "kind": state["kind"], "message": BANNER.get(state["kind"], "The model is unavailable. Running in basic mode."),
            "still_works": ALLOWED, "needs_model": list(NEEDS_MODEL)}


def stored() -> dict[str, Any] | None:
    """What a run keeps about the model: the state it started in and why, with what needs the model."""
    state = unavailable()
    if state is None:
        return None
    return {"state": "unavailable", "kind": state["kind"], "message": state["message"], "detail": state["detail"],
            "status": state["status"], "needs_model": list(NEEDS_MODEL)}
