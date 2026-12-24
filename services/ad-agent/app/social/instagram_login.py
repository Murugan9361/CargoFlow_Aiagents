"""Instagram login through Facebook (Meta). The admin logs in once, from the Connect page.

The Page token is kept encrypted (CARGOFLOW_MASTER_KEY) and is never returned by the API or written to a log.
The app secret goes to Meta in a request body, and tokens in a header, so neither is ever in a URL.
Logging in finds the Instagram account, and the Page's location if the Page has one. Posting is separate
(instagram_publish) and is a dry run unless POST_MODE=live.
"""
import os
import secrets
import threading
import time
from typing import Any, NamedTuple
from urllib.parse import quote, urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.keystore import KeystoreError, SecretBox
from cargoflow_shared.logging import register_secret

from app.social import graph, instagram, instagram_publish, meta
from app.studio import models as m

PLATFORM = "instagram"
DIALOG = "https://www.facebook.com/v21.0/dialog/oauth"
SCOPES = "pages_show_list,pages_read_engagement,instagram_basic,instagram_content_publish"
FIELDS = "id,name,access_token,location,instagram_business_account{id,username,name,profile_picture_url}"
ACCOUNT_RULE = "Posting needs a Business or Creator Instagram account that is linked to a Facebook Page"
STATE_SECONDS = 600
_states: dict[str, tuple[str, str, bool, float]] = {}
_lock = threading.Lock()


class LoginError(Exception):
    """A problem the admin can fix. The message is safe to show: it never holds a secret."""


class Started(NamedTuple):
    """Who pressed Log in, and whether the login runs in a popup window (otherwise it takes over the page)."""

    company: str
    user: str
    popup: bool


class Outcome(NamedTuple):
    ok: bool
    message: str


def redirect_uri() -> str:
    return os.environ.get("META_REDIRECT_URI", "").strip() or "http://localhost:8002/oauth/meta/callback"


def frontend_url() -> str:
    return (os.environ.get("FRONTEND_URL", "").strip() or "http://localhost:5174").rstrip("/")


def new_state(company: str, user: str, popup: bool = False) -> str:
    """A one-time value that ties the answer from Meta to the admin who clicked Log in."""
    nonce, now = secrets.token_urlsafe(24), time.monotonic()
    with _lock:
        for old in [k for k, v in _states.items() if v[3] < now]:
            del _states[old]
        _states[nonce] = (company, user, popup, now + STATE_SECONDS)
    return f"{PLATFORM}:{nonce}"


def take_state(state: str | None) -> Started | None:
    """Who started this login, for a state we issued and have not used yet; None for anything else."""
    if not state or not state.startswith(f"{PLATFORM}:"):
        return None
    with _lock:
        entry = _states.pop(state.split(":", 1)[1], None)
    return Started(entry[0], entry[1], entry[2]) if entry and entry[3] >= time.monotonic() else None


def login_url(company: str, user: str, popup: bool = False) -> str:
    if missing := meta.connect()["missing"]:
        raise LoginError(f"Add {' and '.join(missing)} to infra/.env first")
    query = urlencode({"client_id": os.environ["META_APP_ID"].strip(), "redirect_uri": redirect_uri(),
                       "state": new_state(company, user, popup), "scope": SCOPES, "response_type": "code"})
    return f"{DIALOG}?{query}"


def _graph(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return graph.call(method, path, error=LoginError, refused="Facebook refused the login", **kwargs)


def _https(url: Any) -> str:
    """The picture address, only if it is a plain https address. Anything else is dropped."""
    return url if isinstance(url, str) and url.startswith("https://") and len(url) <= 2000 else ""


def _place(page: dict[str, Any]) -> tuple[str, str]:
    """(the Page's id, a readable name) when the Page has a location set. Otherwise ("", ""): the post has no location.

    A location is never guessed. The Page must say where it is: a city, a street or a point on the map.
    """
    place = page.get("location")
    if not isinstance(place, dict):
        return "", ""
    city, country, street = (str(place.get(key) or "").strip() for key in ("city", "country", "street"))
    point = place.get("latitude") is not None and place.get("longitude") is not None
    if not (city or street or point):
        return "", ""
    return str(page["id"]), ", ".join(part for part in (str(page["name"]), city, country) if part)[:200]


def exchange(code: str) -> dict[str, str]:
    """Trades the code for the Page token, then finds the linked Page and its Instagram account."""
    app_id, secret = os.environ.get("META_APP_ID", "").strip(), os.environ.get("META_APP_SECRET", "").strip()
    if not app_id or not secret:
        raise LoginError("META_APP_ID and META_APP_SECRET are not set")
    register_secret(secret)
    app = {"client_id": app_id, "client_secret": secret}
    short = _graph("POST", "/oauth/access_token", data={**app, "redirect_uri": redirect_uri(), "code": code}).get("access_token")
    if not short:
        raise LoginError("Facebook did not return a login token")
    register_secret(short)
    token = _graph("POST", "/oauth/access_token", data={**app, "grant_type": "fb_exchange_token", "fb_exchange_token": short}).get("access_token") or short
    register_secret(token)
    pages = _graph("GET", "/me/accounts", params={"fields": FIELDS, "limit": 100}, headers={"Authorization": f"Bearer {token}"}).get("data", [])
    wanted = str(instagram.get_account().get("linked_page") or "").strip()
    if not pages:
        raise LoginError(f"This Facebook login manages no Page. {ACCOUNT_RULE}. Log in with the Facebook account that manages the Page {wanted}")
    page = next((p for p in pages if str(p.get("name", "")).casefold() == wanted.casefold()), None)
    if page is None:
        raise LoginError(f"The Facebook Page {wanted} was not found for this login. {ACCOUNT_RULE}. Log in with the Facebook account that manages it")
    account = page.get("instagram_business_account")
    if not account or not page.get("access_token"):
        raise LoginError(f"The Facebook Page {page['name']} has no Business or Creator Instagram account linked to it. "
                         "Switch the Instagram account to a Business or Creator account, link it to the Page, then connect again")
    register_secret(page["access_token"])
    username = str(account.get("username", ""))
    location_id, location_name = _place(page)
    return {"account_id": str(account["id"]), "username": username, "name": str(account.get("name") or username),
            "avatar_url": _https(account.get("profile_picture_url")), "page_id": str(page["id"]),
            "page_name": str(page["name"]), "token": page["access_token"],
            "location_id": location_id, "location_name": location_name}


def get(s: Session, company: str) -> m.StudioConnection | None:
    return s.scalar(select(m.StudioConnection).where(m.StudioConnection.company_id == company, m.StudioConnection.platform == PLATFORM))


def save(s: Session, company: str, user: str, found: dict[str, str]) -> m.StudioConnection:
    try:
        token = SecretBox.from_env().encrypt(found["token"])
    except KeystoreError:
        raise LoginError("CARGOFLOW_MASTER_KEY is not set, so the login cannot be stored") from None
    row = get(s, company) or m.StudioConnection(company_id=company, platform=PLATFORM)
    row.account_id, row.username, row.page_id, row.page_name = found["account_id"], found["username"], found["page_id"], found["page_name"]
    row.name, row.avatar_url = found.get("name") or found["username"], found.get("avatar_url", "")
    row.location_id, row.location_name = found.get("location_id", ""), found.get("location_name", "")
    row.auth_kind, row.account_type = found.get("auth", "facebook"), found.get("account_type", "")
    row.token, row.connected_by = token, user
    s.add(row)
    s.commit()
    return row


def access_token(row: m.StudioConnection) -> str:
    """The Page token, decrypted for one call to Meta. Never return it from the API or log it."""
    try:
        return SecretBox.from_env().decrypt(row.token)
    except KeystoreError as exc:
        raise LoginError(graph.AGAIN if row.auth_kind == "instagram" else graph.EXPIRED) from None  # unreadable: log in again


def remove(s: Session, company: str) -> None:
    if row := get(s, company):
        s.delete(row)
        s.commit()


def public(row: m.StudioConnection | None) -> dict[str, Any] | None:
    """What the page may see about a login. The token is never part of it."""
    if row is None:
        return None
    return {"account_id": row.account_id, "username": row.username, "name": row.name or row.username,
            "avatar_url": row.avatar_url or None, "page_name": row.page_name, "location": location(row),
            "auth": row.auth_kind, "account_type": row.account_type,
            "connected_by": row.connected_by, "connected_at": row.updated_at}


def location(row: m.StudioConnection | None) -> dict[str, str] | None:
    """The Page's location, as it was when the admin logged in. None when the Page has none: the post then has no location."""
    return {"id": row.location_id, "name": row.location_name} if row is not None and row.location_id else None


def status(s: Session, company: str) -> dict[str, Any]:
    found, account, dry = meta.connect(), instagram.get_account(), instagram_publish.dry_run()
    row = get(s, company)
    return {"configured": not found["missing"], "missing": found["missing"], "connected": row is not None, "account": public(row),
            "username": account.get("username"), "linked_page": account.get("linked_page"), "redirect_uri": redirect_uri(),
            "post_mode": instagram_publish.post_mode(), "dry_run": dry,
            "live_problems": [] if dry else instagram_publish.problems()}


def complete(s: Session, claimed: Started, code: str | None, error: str | None) -> Outcome:
    """Finishes a login that we started and says how it went. The message is safe to show."""
    if error or not code:
        return Outcome(False, "The Instagram login was cancelled")
    try:
        save(s, claimed.company, claimed.user, exchange(code))
    except LoginError as exc:
        return Outcome(False, str(exc))
    return Outcome(True, "Instagram is connected")


def back_to_page(outcome: Outcome) -> str:
    """The Connect page address, with the outcome in it, for a login that took over the whole page."""
    back = f"{frontend_url()}/connect"
    return f"{back}?connected={PLATFORM}" if outcome.ok else f"{back}?error={quote(outcome.message)}"
