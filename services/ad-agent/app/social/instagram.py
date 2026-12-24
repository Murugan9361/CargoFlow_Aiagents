"""Instagram Business, DRY-RUN ONLY. Nothing here publishes: post() logs the payload and returns "dry_run".

It uses the same Meta app as the Facebook Page, so the credentials are META_APP_ID and META_APP_SECRET from the
environment (.env). They are never returned, printed or logged. No other secret is used.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any

from app.social.meta import SECRETS

log = logging.getLogger("social.dryrun")
PLATFORM = "instagram"
PLACEMENTS = ("feed", "story")
REGISTRY = Path(__file__).with_name("registry.json")
NOT_LINKED = "not connected: link Instagram to the Page"


def get_account(platform: str = PLATFORM) -> dict[str, Any]:
    """The registry entry for a platform. Raises KeyError if there is none."""
    for account in json.loads(REGISTRY.read_text("utf-8"))["accounts"]:
        if account["platform"] == platform:
            return account
    raise KeyError(platform)


def connect(account: dict[str, Any] | None = None) -> dict[str, Any]:
    """The linked Facebook Page is checked first; without one the answer is NOT_LINKED.

    Then the two Meta credentials: a missing one is reported by name and the values are never exposed.
    """
    account = account or get_account()
    missing = [name for name in SECRETS if not os.environ.get(name, "").strip()]
    if not str(account.get("linked_page") or "").strip():
        return {"connected": False, "missing": missing, "message": NOT_LINKED}
    if missing:
        return {"connected": False, "missing": missing, "message": f"not connected: add {' and '.join(missing)} to .env"}
    return {"connected": True, "missing": [], "message": "connected"}


class InstagramAdapter:
    def __init__(self, account: dict[str, Any] | None = None) -> None:
        self.account = account or get_account()
        self._posted: set[tuple[int, str]] = set()

    def post(self, version_id: int, version_status: str, text: str, placement: str = "feed") -> str:
        """Returns "dry_run" or "blocked". Raises ValueError for an unknown placement, an unapproved version,
        or a version already posted to that placement. Feed and story payloads are only logged.
        """
        if placement not in PLACEMENTS:
            raise ValueError(f"Unknown placement: {placement}")
        if version_status != "approved":
            raise ValueError("Only approved versions can be posted")
        if self.account["status"] != "verified":
            return "blocked"
        if (version_id, placement) in self._posted:
            raise ValueError("This version was already posted")
        log.info("dry run, nothing posted: %s", json.dumps(
            {"platform": PLATFORM, "placement": placement, "account_id": self.account["account_id"],
             "username": self.account["username"], "version_id": version_id, "text": text}, ensure_ascii=False))
        self._posted.add((version_id, placement))
        return "dry_run"
