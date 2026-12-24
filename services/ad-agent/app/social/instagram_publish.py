"""Posting one picture to Instagram through the Graph API. Or only logging it: a dry run.

POST_MODE decides which. It is a dry run unless it says exactly live, so a missing or odd value never posts.

A real post needs a public https address for the picture, because Instagram fetches it from there:
PUBLIC_BASE_URL must reach this service (a tunnel such as ngrok is enough). The picture is served from an address
nobody can guess, and only for a few minutes. Then the post is made in two steps, as the Graph API wants:
a media container with the picture's address and the caption, and then the publishing of that container.
"""
import base64
import ipaddress
import os
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from app.social import graph

PLATFORM = "instagram_feed"
MAX_CAPTION = 2200  # Instagram's own limit
MAX_TAGS = 30
MAX_IMAGE = 8 * 1024 * 1024  # Instagram's own limit
IMAGE_SECONDS = 900
WAIT_SECONDS = 60
_images: dict[str, tuple[float, bytes]] = {}
_lock = threading.Lock()


class PublishError(Exception):
    """Why a post failed. The message is safe to show: it never holds a token."""


class Unconfirmed(PublishError):
    """The last step may have worked although Instagram did not say so. It must not be tried again without a look at Instagram."""


def post_mode() -> str:
    """live only when POST_MODE says exactly live (in any case). Anything else, or nothing, is dry_run."""
    return "live" if os.environ.get("POST_MODE", "").strip().lower() == "live" else "dry_run"


def dry_run() -> bool:
    return post_mode() != "live"


def public_base() -> str:
    return os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")


def _private(host: str) -> bool:
    if host == "localhost" or host.endswith((".local", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified


def problems() -> list[str]:
    """What is missing before a real post can work. Empty means ready."""
    base = public_base()
    if not base:
        return ["PUBLIC_BASE_URL is not set"]
    parsed = urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ["PUBLIC_BASE_URL is not a web address"]
    if parsed.scheme != "https":
        return ["PUBLIC_BASE_URL must start with https://"]
    if _private(parsed.hostname):
        return ["PUBLIC_BASE_URL must be an address Instagram can reach, not localhost or a private network"]
    return []


def caption_problems(text: str) -> list[str]:
    """Instagram's own limits on a caption."""
    found = []
    if not text.strip():
        found.append("The caption is empty")
    if len(text) > MAX_CAPTION:
        found.append(f"Instagram allows {MAX_CAPTION} characters in a caption, this has {len(text)}")
    if text.count("#") > MAX_TAGS:
        found.append(f"Instagram allows {MAX_TAGS} hashtags, this has {text.count('#')}")
    return found


def decode_image(data: str | None) -> bytes:
    """The picture the page sends: a JPEG as base64, with or without the start of a data address."""
    if not data:
        raise PublishError("The picture is missing")
    try:
        jpeg = base64.b64decode(data.split(",", 1)[1] if data.startswith("data:") else data, validate=True)
    except (ValueError, IndexError):
        raise PublishError("The picture is not valid") from None
    if not jpeg.startswith(b"\xff\xd8\xff"):
        raise PublishError("Instagram takes only JPEG pictures")
    if len(jpeg) > MAX_IMAGE:
        raise PublishError("The picture is over 8 MB, which is Instagram's limit")
    return jpeg


def stage(jpeg: bytes) -> str:
    """Keeps the picture for a few minutes under a name nobody can guess. Returns that name."""
    name, now = secrets.token_urlsafe(32), time.monotonic()
    with _lock:
        for old in [k for k, v in _images.items() if v[0] < now]:
            del _images[old]
        _images[name] = (now + IMAGE_SECONDS, jpeg)
    return name


def fetch(name: str) -> bytes | None:
    with _lock:
        entry = _images.get(name)
    return entry[1] if entry and entry[0] >= time.monotonic() else None


def drop(name: str) -> None:
    with _lock:
        _images.pop(name, None)


def image_url(name: str) -> str:
    return f"{public_base()}/public/instagram/{name}.jpg"


def _call(method: str, path: str, api: str = "facebook", **kwargs: Any) -> dict[str, Any]:
    if api == "instagram":  # Instagram Login: graph.instagram.com, and Instagram's own words for a refusal
        kwargs = {**kwargs, "base": graph.INSTAGRAM, "expired": graph.AGAIN, "verbatim": True}
    return graph.call(method, path, error=PublishError, refused="Instagram refused the post", **kwargs)


def _wait_until_ready(container: str, headers: dict[str, str], api: str = "facebook") -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        state = _call("GET", f"/{container}", api, headers=headers, params={"fields": "status_code,status"})
        code = state.get("status_code")
        if code in (None, "FINISHED"):
            return
        if code in ("ERROR", "EXPIRED"):
            raise PublishError(f"Instagram could not use the picture: {str(state.get('status') or code)[:200]}")
        if time.monotonic() > deadline:
            raise PublishError("Instagram took too long to prepare the picture")
        time.sleep(2)


def publish(account_id: str, token: str, jpeg: bytes, caption: str, alt_text: str | None = None,
            location_id: str | None = None, api: str = "facebook") -> tuple[str, str | None]:
    """Posts one picture with its caption. Returns (the post's id, its link). The link can be missing.

    `alt_text` describes the picture. `location_id` is the Page whose location the post is tagged with: with none, the
    post has no location. Not retried by the caller: once Instagram has published, a second try would post it twice.
    """
    if found := problems():
        raise PublishError("; ".join(found))
    if found := caption_problems(caption):
        raise PublishError("; ".join(found))
    headers = {"Authorization": f"Bearer {token}"}
    name = stage(jpeg)
    fields = {"image_url": image_url(name), "caption": caption}
    if alt_text:
        fields["alt_text"] = alt_text
    if location_id:
        fields["location_id"] = location_id
    try:
        container = _call("POST", f"/{account_id}/media", api, headers=headers, data=fields).get("id")
        if not container:
            raise PublishError("Instagram answered without an id")
        _wait_until_ready(container, headers, api)
        published = _call("POST", f"/{account_id}/media_publish", api, headers=headers, data={"creation_id": container}, lost=Unconfirmed)
    except Unconfirmed as exc:
        raise Unconfirmed(f"{exc}. The post may already be on Instagram: look there before posting again") from None
    finally:
        drop(name)
    media = published.get("id")
    if not media:
        raise Unconfirmed("Instagram answered without a post id. The post may already be on Instagram: look there before posting again")
    try:
        link = _call("GET", f"/{media}", api, headers=headers, params={"fields": "permalink"}).get("permalink")
    except PublishError:
        link = None  # the post is live: only its link is missing
    return str(media), link if isinstance(link, str) and link.startswith("https://") else None
