"""One adapter per free platform. All run in DRY-RUN: the payload is logged and nothing is sent.

Tokens come only from environment variables, or from the JSON file named by SOCIAL_SECRETS_FILE.
Live posting is written only for Instagram, and only runs when POST_MODE=live is set.
Every other platform stays a dry run: DRY_RUN cannot be switched off for them.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.social import google_business, instagram_login, instagram_publish
from app.studio import data, safety

log = logging.getLogger("social.dryrun")
DRY_RUN = True
# Until the Google account is verified, its posts are still accepted as dry runs. Set False to block them again.
# It only ever applies while DRY_RUN is on, so it cannot let an unverified account post for real.
GOOGLE_UNVERIFIED_DRY_RUN = True
_google = google_business.GoogleBusinessAdapter()  # one instance, so it remembers which versions it already sent


def is_dry_run(platform: str) -> bool:
    """True when a post to this platform is only logged. Instagram follows POST_MODE: it posts only when that is live."""
    return instagram_publish.dry_run() if platform == instagram_publish.PLATFORM else DRY_RUN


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
        """A dry run: the payload is logged and nothing is sent. Returns the platform's post id."""
        if not is_dry_run(self.platform):
            raise NotImplementedError("A real post goes through post_live")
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

    def post_live(self, s: Session, payload: dict[str, Any], jpeg: bytes) -> tuple[str, str | None]:
        """A real post, with the picture as a JPEG. Only Instagram has this, and only with POST_MODE=live.

        Returns (the post's id, its link). Instagram does not always give the link.
        """
        if self.platform != instagram_publish.PLATFORM or instagram_publish.dry_run():
            raise NotImplementedError("Live posting is not built for this platform")
        login = instagram_login.get(s, payload["company_id"])
        if login is None:
            raise RuntimeError("Log in to Instagram first")
        return instagram_publish.publish(login.account_id, instagram_login.access_token(login), jpeg, payload["text"],
                                         payload.get("alt_text"), payload.get("location_id"), login.auth_kind or "facebook")

    def get_post_link(self, post_id: str) -> str | None:
        """The address of the post. A dry run has none, and neither does a post that came back without one."""
        if is_dry_run(self.platform):
            return None
        return post_id if post_id.startswith("https://") else None


def get_adapter(platform: str) -> Adapter:
    return Adapter(platform)
