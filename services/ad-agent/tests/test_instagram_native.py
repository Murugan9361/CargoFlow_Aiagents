"""Instagram login with Instagram itself (no Facebook), and posting through it. Instagram's answers are simulated."""
import logging
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.social import graph, instagram_login, instagram_native, instagram_publish
from cargoflow_shared.keystore import SecretBox
from test_drafts import client  # noqa: F401
from test_google_business import ROOT, _tracked_files
from test_instagram_connect import (ANN, IMAGE, JPEG, PERMALINK, OTHER, Reply, _setup, approved, callback,  # noqa: F401
                                    make, posts, stored, version, written)
from test_instagram_connect import details, post

REDIRECT = "http://api.test/oauth/instagram/callback"
CANCELLED = "Instagram login was cancelled."
WRONG_TYPE = "This Instagram account must be a Business or Creator account."
AGAIN = "Please log in to Instagram again."


@pytest.fixture(autouse=True)
def _instagram_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INSTAGRAM_APP_ID", "ig-app-id-555")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "ig-app-secret-abc")
    monkeypatch.setenv("INSTAGRAM_REDIRECT_URI", REDIRECT)


def fake_instagram(monkeypatch: pytest.MonkeyPatch, kind: str = "BUSINESS", fail: dict | None = None, wrapped: bool = False) -> list:
    """A pretend instagram.com login: the code, the short and long tokens, and the account. Returns every call made."""
    calls: list = []

    def fake(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url in fail if fail else False:
            status, body = fail[url]
            return Reply(status, body)
        if url == "https://api.instagram.com/oauth/access_token":
            item = {"access_token": "IGAA-SHORT-TOKEN", "user_id": "app-scoped-1", "permissions": "instagram_business_basic"}
            return Reply(200, {"data": [item]} if wrapped else item)
        if url == "https://graph.instagram.com/access_token":
            return Reply(200, {"access_token": "IGAA-LONG-TOKEN", "token_type": "bearer", "expires_in": 5183944})
        if url == "https://graph.instagram.com/me":
            return Reply(200, {"user_id": "ig777", "username": "ad_agent_demo", "account_type": kind})
        raise AssertionError(url)

    monkeypatch.setattr(graph.httpx, "request", fake)
    return calls


def start(popup: bool = False) -> str:
    return parse_qs(urlparse(instagram_native.login_url("a", "ann", popup)).query)["state"][0]


def callback_ig(client: TestClient, **params):
    return client.get("/oauth/instagram/callback", params=params, follow_redirects=False)


# 1. the login popup opens instagram.com, never facebook.com

def test_the_button_opens_the_instagram_login_page_not_facebook(client: TestClient) -> None:
    response = client.post("/studio/connect/instagram/login", json={"popup": True}, headers=ANN)
    url = response.json()["url"]
    parsed, query = urlparse(url), parse_qs(urlparse(url).query)
    assert (parsed.scheme, parsed.netloc, parsed.path) == ("https", "www.instagram.com", "/oauth/authorize")
    assert "facebook" not in url.lower()
    assert query["client_id"] == ["ig-app-id-555"] and query["redirect_uri"] == [REDIRECT]
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["instagram_business_basic,instagram_business_content_publish"]
    assert query["enable_fb_login"] == ["0"] and query["force_authentication"] == ["1"] and query["force_reauth"] == ["true"]
    assert query["state"][0].startswith("instagram:")
    assert "ig-app-secret-abc" not in url  # the secret never travels in the address


def test_the_default_redirect_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INSTAGRAM_REDIRECT_URI")
    assert instagram_native.redirect_uri() == "http://localhost:8002/oauth/instagram/callback"


def test_the_login_needs_the_instagram_app_credentials(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET"):
        monkeypatch.delenv(name)
    response = client.post("/studio/connect/instagram/login", headers=ANN)
    assert response.status_code == 409 and "INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET" in response.json()["detail"]
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert (status["configured"], status["missing"]) == (False, ["INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET"])


def test_the_facebook_login_code_is_still_there() -> None:
    assert "facebook.com" in instagram_login.DIALOG and callable(instagram_login.exchange)


# 2. the callback: tokens, the account, the type check

def test_the_code_becomes_a_long_lived_token_and_the_account_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_instagram(monkeypatch)
    found = instagram_native.exchange("CODE#_")
    assert (found["account_id"], found["username"], found["account_type"], found["auth"]) == ("ig777", "ad_agent_demo", "BUSINESS", "instagram")
    assert (found["page_id"], found["location_id"]) == ("", "")  # no Facebook Page
    first, second, third = calls
    assert (first[0], first[1]) == ("POST", "https://api.instagram.com/oauth/access_token")
    assert first[2]["data"]["code"] == "CODE" and first[2]["data"]["grant_type"] == "authorization_code"  # "#_" is not part of the code
    assert first[2]["data"]["client_secret"] == "ig-app-secret-abc" and first[2]["data"]["redirect_uri"] == REDIRECT
    assert (second[0], second[1]) == ("GET", "https://graph.instagram.com/access_token")
    assert second[2]["params"]["grant_type"] == "ig_exchange_token" and second[2]["params"]["access_token"] == "IGAA-SHORT-TOKEN"
    assert (third[0], third[1]) == ("GET", "https://graph.instagram.com/me")
    assert third[2]["params"] == {"fields": "user_id,username,account_type"}
    assert third[2]["headers"] == {"Authorization": "Bearer IGAA-LONG-TOKEN"}
    assert all("TOKEN" not in url and "secret" not in url for _m, url, _k in calls)


def test_the_wrapped_token_answer_is_understood(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_instagram(monkeypatch, wrapped=True)
    assert instagram_native.exchange("CODE")["token"] == "IGAA-LONG-TOKEN"


def test_the_callback_saves_the_account_encrypted_and_shows_the_username(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    fake_instagram(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        response = callback_ig(client, code="CODE", state=start(popup=True))
        status = client.get("/studio/connect/instagram", headers=ANN)
        accounts = client.get("/studio/accounts", headers=ANN).json()
    assert response.status_code == 200 and 'data-ok="1"' in response.text and "You can close this window." in response.text
    [row] = stored()
    assert (row.platform, row.account_id, row.username, row.name, row.auth_kind, row.account_type) == (
        "instagram", "ig777", "ad_agent_demo", "@ad_agent_demo", "instagram", "BUSINESS")
    assert "IGAA-LONG-TOKEN" not in row.token and SecretBox.from_env().decrypt(row.token) == "IGAA-LONG-TOKEN"
    body = status.json()
    assert body["connected"] is True and body["account"]["name"] == "@ad_agent_demo" and body["account"]["auth"] == "instagram"
    entry = next(a for a in accounts if a["platform"] == "instagram")
    assert entry["connected"] is True and entry["status"] == "connected" and entry["details"]["Logged in as"] == "@ad_agent_demo"
    for text in (status.text, response.text, caplog.text, str(accounts)):
        assert "TOKEN" not in text and "ig-app-secret-abc" not in text


def test_the_outcome_says_connected_with_the_username(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    fake_instagram(monkeypatch)
    from sqlalchemy.orm import Session
    with Session(app.state.get_engine()) as s:
        outcome = instagram_native.complete(s, instagram_login.Started("a", "ann", True), "CODE", None)
    assert (outcome.ok, outcome.message) == (True, "Connected: @ad_agent_demo")


@pytest.mark.parametrize("kind", ["BUSINESS", "MEDIA_CREATOR"])
def test_business_and_creator_accounts_are_accepted(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    fake_instagram(monkeypatch, kind=kind)
    assert instagram_native.exchange("CODE")["account_type"] == kind


@pytest.mark.parametrize("kind", ["PERSONAL", "", "CREATOR", "UNKNOWN"])
def test_a_personal_account_is_refused_and_nothing_is_stored(client: TestClient, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    fake_instagram(monkeypatch, kind=kind)
    response = callback_ig(client, code="CODE", state=start(popup=True))
    assert 'data-ok="0"' in response.text and WRONG_TYPE in response.text
    assert stored() == []


def test_a_cancelled_login_says_so_and_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_instagram(monkeypatch)
    for params in ({"error": "access_denied", "state": start(popup=True)}, {"state": start(popup=True)}):
        response = callback_ig(client, **params)
        assert 'data-ok="0"' in response.text and CANCELLED in response.text
    assert stored() == [] and calls == []


def test_instagrams_own_message_is_shown_word_for_word(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_instagram(monkeypatch, fail={"https://api.instagram.com/oauth/access_token": (400, {
        "error_type": "OAuthException", "code": 400, "error_message": "This authorization code has been used"})})
    response = callback_ig(client, code="CODE", state=start(popup=True))
    assert "This authorization code has been used" in response.text and "Instagram refused" not in response.text
    assert stored() == []


def test_a_forged_or_reused_state_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_instagram(monkeypatch)
    state = start(popup=True)
    assert 'data-ok="1"' in callback_ig(client, code="CODE", state=state).text
    again = callback_ig(client, code="CODE", state=state)
    forged = callback_ig(client, code="CODE", state="instagram:forged")
    assert "data-ok" not in again.text and "data-ok" not in forged.text
    assert len(stored()) == 1 and len(calls) == 3  # only the first login talked to Instagram


def test_a_login_that_took_over_the_page_goes_back_to_the_connect_page(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_instagram(monkeypatch)
    response = callback_ig(client, code="CODE", state=start())
    assert response.status_code == 303 and response.headers["location"] == "http://front.test/connect?connected=instagram"


def test_no_facebook_page_is_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_instagram(monkeypatch)
    instagram_native.exchange("CODE")
    assert all("facebook.com" not in url and "/me/accounts" not in url for _m, url, _k in calls)


# 4. posting through the Instagram login

def log_in_native(company: str = "a") -> None:
    from sqlalchemy.orm import Session
    found = {"account_id": "ig777", "username": "ad_agent_demo", "name": "@ad_agent_demo", "avatar_url": "", "page_id": "", "page_name": "",
             "token": "IGAA-LONG-TOKEN", "auth": "instagram", "account_type": "BUSINESS"}
    with Session(app.state.get_engine()) as s:
        instagram_login.save(s, company, "ann", found)


class PretendInstagram:
    """graph.instagram.com for a post: the container, its state, publishing and the link."""

    def __init__(self, fail: str | None = None) -> None:
        self.calls: list = []
        self.fail = fail

    def __call__(self, method, url, **kwargs):
        assert url.startswith("https://graph.instagram.com/"), url  # never Facebook
        path = url.removeprefix("https://graph.instagram.com")
        self.calls.append((method, path, kwargs))
        assert kwargs["headers"] == {"Authorization": "Bearer IGAA-LONG-TOKEN"}  # the token is in a header, not the address
        if (method, path) == ("POST", "/ig777/media"):
            if self.fail == "expired":
                return Reply(400, {"error": {"message": "Error validating access token", "code": 190}})
            if self.fail == "refused":
                return Reply(400, {"error": {"message": "The image could not be fetched from that address"}})
            return Reply(200, {"id": "c1"})
        if (method, path) == ("GET", "/c1"):
            return Reply(200, {"status_code": "FINISHED"})
        if (method, path) == ("POST", "/ig777/media_publish"):
            return Reply(200, {"id": "m1"})
        if (method, path) == ("GET", "/m1"):
            return Reply(200, {"permalink": PERMALINK})
        raise AssertionError((method, path))

    @property
    def paths(self) -> list[str]:
        return [f"{m} {p}" for m, p, _ in self.calls]


def live(monkeypatch: pytest.MonkeyPatch, fail: str | None = None) -> PretendInstagram:
    monkeypatch.setenv("POST_MODE", "live")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    monkeypatch.setattr(instagram_publish.time, "sleep", lambda seconds: None)
    pretend = PretendInstagram(fail)
    monkeypatch.setattr(graph.httpx, "request", pretend)
    return pretend


def test_an_approved_version_is_posted_once_through_the_instagram_host(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = live(monkeypatch)
    log_in_native()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert (item["status"], item["post_id"], item["post_link"]) == ("posted", "m1", PERMALINK)
    assert pretend.paths == ["POST /ig777/media", "GET /c1", "POST /ig777/media_publish", "GET /m1"]
    created = next(k["data"] for m, p, k in pretend.calls if (m, p) == ("POST", "/ig777/media"))
    assert created["image_url"].startswith("https://public.example/public/instagram/") and created["caption"]
    assert "location_id" not in created  # no Facebook Page, so no location
    for again in (post(client, vid, written(client, vid), image=IMAGE), post(client, vid, written(client, vid))):
        assert again.status_code == 409 and "already sent" in again.json()["detail"]
    assert pretend.paths.count("POST /ig777/media_publish") == 1 and len(posts()) == 1


def test_an_unapproved_version_is_refused(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = live(monkeypatch)
    log_in_native()
    draft = version(make(client, product="Draft only"))["version_id"]
    response = post(client, draft, "caption", image=IMAGE)
    assert response.status_code == 409 and "approved" in response.json()["detail"]
    assert pretend.calls == [] and posts() == []


def test_the_default_is_a_dry_run_that_logs_the_payload_and_publishes_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    pretend = PretendInstagram()
    monkeypatch.setattr(graph.httpx, "request", pretend)
    log_in_native()
    vid = approved(client)
    with caplog.at_level(logging.INFO):
        item = post(client, vid, written(client, vid)).json()
    assert item["status"] == "dry_run" and pretend.calls == []
    assert "IGAA-LONG-TOKEN" not in caplog.text


def test_a_real_post_without_a_public_https_address_stops_and_says_so(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = live(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    log_in_native()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and "https://" in item["error"] and pretend.calls == []


def test_an_expired_token_says_to_log_in_again_and_posts_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = live(monkeypatch, fail="expired")
    log_in_native()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and item["error"] == AGAIN
    assert "POST /ig777/media_publish" not in pretend.paths


def test_instagrams_refusal_is_shown_word_for_word(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    live(monkeypatch, fail="refused")
    log_in_native()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["error"] == "The image could not be fetched from that address"


def test_a_saved_login_that_cannot_be_read_says_to_log_in_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    log_in_native()
    monkeypatch.setenv("CARGOFLOW_MASTER_KEY", "not-the-key-it-was-saved-with-AAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
    vid = approved(client)
    response = post(client, vid, "caption")
    assert response.status_code == 409 and response.json()["detail"] == AGAIN


def test_the_facebook_login_still_posts_through_the_facebook_host(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def fake(method, url, **kwargs):
        seen.append(url)
        return Reply(200, {"id": "x", "status_code": "FINISHED", "permalink": PERMALINK})

    monkeypatch.setenv("POST_MODE", "live")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    monkeypatch.setattr(graph.httpx, "request", fake)
    instagram_publish.publish("ig9", "PAGE-TOKEN", JPEG, "caption")
    assert seen and all(url.startswith(graph.GRAPH) for url in seen)


# no secret in the repository

def test_no_secrets_no_instagram_token_or_app_secret_is_committed() -> None:
    import re
    token = re.compile(r"\bIGAA[A-Za-z0-9_-]{30,}")
    assigned = re.compile(r"^[ \t]*INSTAGRAM_APP_(ID|SECRET)[ \t]*[:=][ \t]*(?![\s$#])[^\s#]+", re.MULTILINE)
    for path in _tracked_files():
        if path.suffix.lower() in {".jpg", ".png", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file() or path == __import__("pathlib").Path(__file__).resolve():
            continue
        text = path.read_text("utf-8", errors="ignore")
        assert not token.search(text), f"an Instagram token is in {path.relative_to(ROOT)}"
        if path.name in (".env", ".env.example"):
            assert not assigned.search(text), f"an Instagram app id or secret is filled in {path.relative_to(ROOT)}"
    example = (ROOT / "infra" / ".env.example").read_text("utf-8")
    assert "INSTAGRAM_APP_ID=" in example and "INSTAGRAM_APP_SECRET=" in example
