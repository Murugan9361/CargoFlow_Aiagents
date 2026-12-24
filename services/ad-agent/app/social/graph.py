"""The one place that calls the Facebook Graph API.

Secrets and tokens travel in the request body or in a header, never in the address, so they cannot end up in a log.
A refusal is turned into a short message the admin can read. It never holds a token or a secret.
"""
from typing import Any

import httpx

GRAPH = "https://graph.facebook.com/v21.0"
INSTAGRAM = "https://graph.instagram.com"  # Instagram Login: its own host, no Facebook Page involved
TOKENS = "https://api.instagram.com"  # where Instagram Login trades the code for a token
AGAIN = "Please log in to Instagram again."  # the same expiry, said for a login made with Instagram itself
EXPIRED = "Please connect Instagram again"  # what the admin sees when Meta says the saved login no longer works
EXPIRED_CODES = (190, 102)  # Meta's codes for an access token that has expired, was revoked or is no longer valid
UNSURE_CODES = (1, 2)  # Meta's "unknown error" and "service temporarily unavailable": the request may have been done anyway


def call(method: str, path: str, *, error: type[Exception], refused: str, lost: type[Exception] | None = None,
         base: str = GRAPH, expired: str = EXPIRED, verbatim: bool = False, **kwargs: Any) -> dict[str, Any]:
    """Calls the Graph API and returns the JSON answer. Any problem raises `error` with a message that is safe to show.

    `lost` is for a call that must not be repeated (publishing). When Meta may have done it although the answer did not
    say so (no answer at all, a server error), this raises `lost` instead of `error`.

    `base` picks the host, `expired` the words for an expired login, and `verbatim` shows the vendor's message as it is.
    """
    try:
        response = httpx.request(method, f"{base}{path}", timeout=20, **kwargs)
    except httpx.TransportError as exc:
        raise (lost or error)(f"Could not reach {'Facebook' if base == GRAPH else 'Instagram'}: {type(exc).__name__}") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400 or "error" in body or "error_message" in body:
        detail = body["error"] if isinstance(body.get("error"), dict) else {}
        if detail.get("code") in EXPIRED_CODES:
            raise error(expired)
        said = detail.get("message") or body.get("error_message") or f"HTTP {response.status_code}"  # api.instagram.com says error_message
        message = (str(said) if verbatim else f"{refused}: {said}")[:300]
        raise (lost if lost and (response.status_code >= 500 or detail.get("code") in UNSURE_CODES) else error)(message)
    return body
