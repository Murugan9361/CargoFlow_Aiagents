"""The one place that calls the Facebook Graph API.

Secrets and tokens travel in the request body or in a header, never in the address, so they cannot end up in a log.
A refusal is turned into a short message the admin can read. It never holds a token or a secret.
"""
from typing import Any

import httpx

GRAPH = "https://graph.facebook.com/v21.0"


def call(method: str, path: str, *, error: type[Exception], refused: str, **kwargs: Any) -> dict[str, Any]:
    """Calls the Graph API and returns the JSON answer. Any problem raises `error` with a message that is safe to show."""
    try:
        response = httpx.request(method, f"{GRAPH}{path}", timeout=20, **kwargs)
    except httpx.TransportError as exc:
        raise error(f"Could not reach Facebook: {type(exc).__name__}") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400 or "error" in body:
        reason = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else None
        raise error(f"{refused}: {reason or f'HTTP {response.status_code}'}"[:300])
    return body
