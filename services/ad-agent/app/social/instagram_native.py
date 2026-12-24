"""Instagram login with Instagram itself ("Instagram API with Instagram Login"). No Facebook screen, no Facebook Page.

The admin logs in on instagram.com in a popup, so this app never sees the password. Instagram sends the admin back
with a one-time code. The code becomes a short-lived token, which becomes a long-lived one (about 60 days). Only a
BUSINESS or MEDIA_CREATOR account is accepted. The long-lived token is kept encrypted (CARGOFLOW_MASTER_KEY) in the
same table as the Facebook login, and is never returned by the API or written to a log.

The Facebook login (instagram_login.py) is still there. This module only replaces what the Log in button opens.
Checked against Meta's current docs: instagram-api-with-instagram-login/business-login and /content-publishing.
"""
import logging
import os
from typing import Any
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from cargoflow_shared.logging import register_secret

from app.social import graph, instagram, instagram_login, instagram_publish
from app.social.instagram_login import LoginError, Outcome, Started

PLATFORM = instagram_login.PLATFORM
AUTHORIZE = "https://www.instagram.com/oauth/authorize"
SCOPES = "instagram_business_basic,instagram_business_content_publish"
SECRETS = ("INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET")
ACCEPTED = ("BUSINESS", "MEDIA_CREATOR")
CANCELLED = "Instagram login was cancelled."
WRONG_TYPE = "This Instagram account must be a Business or Creator account."

# The long-lived token exchange is a GET that must carry the app secret in its address. Keep the HTTP client's own
# request line (which would show that address) out of the logs.
logging.getLogger("httpx").setLevel(logging.WARNING)


def missing() -> list[str]:
    return [name for name in SECRETS if not os.environ.get(name, "").strip()]


def redirect_uri() -> str:
    return os.environ.get("INSTAGRAM_REDIRECT_URI", "").strip() or "http://localhost:8002/oauth/instagram/callback"


def login_url(company: str, user: str, popup: bool = False) -> str:
    """The instagram.com login address. The popup opens it, and Facebook login is switched off in it."""
    if found := missing():
        raise LoginError(f"Add {' and '.join(found)} to infra/.env first")
    query = urlencode({
        "client_id": os.environ["INSTAGRAM_APP_ID"].strip(),
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPES,
        "state": instagram_login.new_state(company, user, popup),
        "enable_fb_login": 0,  # do not offer "Log in with Facebook"
        "force_authentication": 1,  # always show the login, even if the browser is already logged in
        "force_reauth": "true",  # the same, under the name Meta documents today
    })
    return f"{AUTHORIZE}?{query}"


def _call(method: str, path: str, base: str, **kwargs: Any) -> dict[str, Any]:
    """One call to Instagram. A refusal is shown word for word, and an expired login says to log in again."""
    return graph.call(method, path, base=base, error=LoginError, refused="Instagram refused the login",
                      expired=graph.AGAIN, verbatim=True, **kwargs)


def exchange(code: str) -> dict[str, str]:
    """Trades the code for a long-lived token and reads the account. Refuses a personal account."""
    app_id, secret = os.environ.get("INSTAGRAM_APP_ID", "").strip(), os.environ.get("INSTAGRAM_APP_SECRET", "").strip()
    if not app_id or not secret:
        raise LoginError("INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET are not set")
    register_secret(secret)
    code = code.split("#", 1)[0].strip()  # Instagram may add "#_" to the code. It is not part of it
    answer = _call("POST", "/oauth/access_token", graph.TOKENS, data={
        "client_id": app_id, "client_secret": secret, "grant_type": "authorization_code",
        "redirect_uri": redirect_uri(), "code": code})
    first = answer["data"][0] if isinstance(answer.get("data"), list) and answer["data"] else answer
    short = first.get("access_token")
    if not short:
        raise LoginError("Instagram did not return a login token")
    register_secret(short)
    long = _call("GET", "/access_token", graph.INSTAGRAM, params={
        "grant_type": "ig_exchange_token", "client_secret": secret, "access_token": short}).get("access_token") or short
    register_secret(long)
    me = _call("GET", "/me", graph.INSTAGRAM, params={"fields": "user_id,username,account_type"},
               headers={"Authorization": f"Bearer {long}"})
    kind = str(me.get("account_type") or "").upper()
    if kind not in ACCEPTED:
        raise LoginError(WRONG_TYPE)
    username = str(me.get("username") or "")
    account_id = str(me.get("user_id") or me.get("id") or first.get("user_id") or "")
    if not account_id or not username:
        raise LoginError("Instagram did not say which account this is")
    return {"account_id": account_id, "username": username, "name": f"@{username}", "avatar_url": "", "page_id": "",
            "page_name": "", "token": long, "location_id": "", "location_name": "",  # no Facebook Page: no location
            "auth": "instagram", "account_type": kind}


def complete(s: Session, claimed: Started, code: str | None, error: str | None) -> Outcome:
    """Finishes a login that we started and says how it went. The message is safe to show."""
    if error or not code:
        return Outcome(False, CANCELLED)
    try:
        row = instagram_login.save(s, claimed.company, claimed.user, exchange(code))
    except LoginError as exc:
        return Outcome(False, str(exc))
    return Outcome(True, f"Connected: @{row.username}")


def status(s: Session, company: str) -> dict[str, Any]:
    """The same answer the Connect screens already read, for the Instagram login."""
    row, dry = instagram_login.get(s, company), instagram_publish.dry_run()
    found = missing()
    return {"configured": not found, "missing": found, "connected": row is not None, "account": instagram_login.public(row),
            "username": instagram.get_account().get("username"), "linked_page": None, "redirect_uri": redirect_uri(),
            "post_mode": instagram_publish.post_mode(), "dry_run": dry,
            "live_problems": [] if dry else instagram_publish.problems()}
