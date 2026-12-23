"""One adapter per free platform. All run in DRY-RUN: the payload is logged and nothing is sent.

Tokens come only from environment variables, or from the JSON file named by SOCIAL_SECRETS_FILE.
Live posting is not written yet, so DRY_RUN cannot be switched off.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any

from app.social import google_business
from app.studio import data, safety

log = logging.getLogger("social.dryrun")
DRY_RUN = True
# Until the Google account is verified, its posts are still accepted as dry runs. Set False to block them again.
# It only ever applies while DRY_RUN is on, so it cannot let an unverified account post for real.
GOOGLE_UNVERIFIED_DRY_RUN = True
_google = google_business.GoogleBusinessAdapter()  # one instance, so it remembers which versions it already sent


class Adapter:
    def __init__(self, platform: str) -> None:
        self.platform = platform
        self.rule = data.platforms()["platforms"][platform]

    def connect(self) -> bool:
        """True when a token is configured. The token itself is never returned or logged."""
        if self.platform == "google_business":
            return google_business.connect()["connected"]
        name = self.rule["token"]
        if os.environ.get(name):
            return True
        secrets = os.environ.get("SOCIAL_SECRETS_FILE")
        return bool(secrets and Path(secrets).is_file() and json.loads(Path(secrets).read_text("utf-8")).get(name))

    def check_limits(self, poster_type: str, text: str) -> list[str]:
        return safety.platform_problems(self.platform, poster_type, text)

    def resize_asset(self, version_id: int, language: str, poster_type: str) -> dict[str, Any]:
        size = self.rule["size"]
        width, height = data.platforms()["sizes"][size]
        animated = bool(self.rule.get("animated")) or (poster_type == "video_teaser" and self.platform == "instagram_feed")
        return {
            "size": size, "width": width, "height": height, "animated": animated,
            "path": f"/studio/versions/{version_id}/poster?language={language}&size={size}&animated={str(animated).lower()}",
        }

    def post(self, payload: dict[str, Any]) -> str:
        """Returns the platform's post id."""
        if not DRY_RUN:
            raise NotImplementedError("Live posting is not built yet")
        if self.platform == "google_business":
            return self._post_google(payload)
        log.info("dry run, nothing posted: %s", json.dumps(payload, ensure_ascii=False))
        return f"dry-run-{self.platform}-{payload['version_id']}"

    def _post_google(self, payload: dict[str, Any]) -> str:
        """Dry-run only. The posting service has already checked that this is the approved current version."""
        outcome = _google.post(payload["version_id"], "approved", payload["text"],
                               allow_unverified_dry_run=DRY_RUN and GOOGLE_UNVERIFIED_DRY_RUN)
        if outcome == "blocked":
            raise RuntimeError("Google Business Profile is not verified yet, so nothing was posted")
        return f"dry-run-{self.platform}-{payload['version_id']}"

    def get_post_link(self, post_id: str) -> str | None:
        return None if DRY_RUN else post_id


def get_adapter(platform: str) -> Adapter:
    return Adapter(platform)
