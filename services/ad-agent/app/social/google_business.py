"""Google Business Profile, DRY-RUN ONLY. Nothing here publishes: post() logs the payload and returns "dry_run".

Credentials come from GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET in the environment (.env).
They are never returned, printed or logged.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger("social.dryrun")
PLATFORM = "google_business_profile"
REGISTRY = Path(__file__).with_name("registry.json")
SECRETS = ("GOOGLE_BUSINESS_CLIENT_ID", "GOOGLE_BUSINESS_CLIENT_SECRET")


def get_account(platform: str = PLATFORM) -> dict[str, Any]:
    """The registry entry for a platform. Raises KeyError if there is none."""
    for account in json.loads(REGISTRY.read_text("utf-8"))["accounts"]:
        if account["platform"] == platform:
            return account
    raise KeyError(platform)


def connect() -> dict[str, Any]:
    """Checks the two credentials are set. A missing one is reported by name; the values are never exposed."""
    missing = [name for name in SECRETS if not os.environ.get(name, "").strip()]
    return {"connected": not missing, "missing": missing}


def accounts() -> list[dict[str, Any]]:
    """The registered accounts for the Accounts screen. Credentials are only reported as added or missing, never returned."""
    found = connect()
    return [{**account, "label": "Google Business Profile", "credentials_set": found["connected"], "missing": found["missing"]}
            for account in json.loads(REGISTRY.read_text("utf-8"))["accounts"] if account["platform"] == PLATFORM]


class GoogleBusinessAdapter:
    def __init__(self, account: dict[str, Any] | None = None) -> None:
        self.account = account or get_account()
        self._posted: set[int] = set()

    def post(self, version_id: int, version_status: str, text: str, *, allow_unverified_dry_run: bool = False) -> str:
        """Returns "dry_run" or "blocked". Raises ValueError for an unapproved version or one already posted.

        An account that is not verified is "blocked", unless the caller says a dry run is fine. Even then
        nothing is published: this method only ever logs.
        """
        if version_status != "approved":
            raise ValueError("Only approved versions can be posted")
        if self.account["status"] != "verified" and not allow_unverified_dry_run:
            return "blocked"
        if version_id in self._posted:
            raise ValueError("This version was already posted")
        log.info("dry run, nothing posted: %s", json.dumps(
            {"platform": PLATFORM, "account_id": self.account["account_id"], "account_status": self.account["status"],
             "version_id": version_id, "text": text}, ensure_ascii=False))
        self._posted.add(version_id)
        return "dry_run"
