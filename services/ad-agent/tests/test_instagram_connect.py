"""The Connect page's Instagram login, the caption, and posting one approved ad. Meta's and Instagram's answers are simulated."""
import base64
import hashlib
import re
import socket
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import app
from app.social import adapters, caption, graph, instagram_login, instagram_publish
from app.studio import models as m
from cargoflow_shared.keystore import SecretBox
from test_drafts import client  # noqa: F401
from test_studio_flow import ANN, OTHER, approved, make, version

AVATAR = "https://scontent.example/ad_agent_demo.jpg"
PAGES = [
    {"id": "p1", "name": "Other Page", "access_token": "OTHER-TOKEN"},
    {"id": "p2", "name": "AD.Agent", "access_token": "PAGE-TOKEN",
     "instagram_business_account": {"id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "profile_picture_url": AVATAR}},
]
CONTENT = {
    "languages": ["english", "tamil"],
    "best": {
        "english": {"headline": "Fast air freight", "primary_text": "Ship electronics in two days.", "cta": "WhatsApp us"},
        "tamil": {"headline": "விரைவான சரக்கு", "primary_text": "இரண்டு நாட்களில்.", "cta": "எங்களை அழைக்கவும்"},
    },
}
JPEG = b"\xff\xd8\xff\xe0" + b"picture" * 20 + b"\xff\xd9"
IMAGE = base64.b64encode(JPEG).decode()
PERMALINK = "https://www.instagram.com/p/POSTED/"


class Reply:
    def __init__(self, status: int, body: dict) -> None:
        self.status_code, self._body, self.content = status, body, b"x"

    def json(self) -> dict:
        return self._body


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state, "studio_kit", None)
    monkeypatch.setenv("META_APP_ID", "app-id-123")
    monkeypatch.setenv("META_APP_SECRET", "app-secret-xyz")
    monkeypatch.setenv("CARGOFLOW_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("FRONTEND_URL", "http://front.test")
    monkeypatch.setenv("META_REDIRECT_URI", "http://api.test/oauth/meta/callback")
    monkeypatch.delenv("INSTAGRAM_DRY_RUN", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    instagram_login._states.clear()
    instagram_publish._images.clear()


def fake_meta(monkeypatch: pytest.MonkeyPatch, pages=None, status: int = 200, body: dict | None = None) -> list:
    """Replaces the calls to Meta's login. Returns every call made, so a test can look at what was sent."""
    calls: list = []

    def fake(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if body is not None:
            return Reply(status, body)
        if url.endswith("/oauth/access_token"):
            return Reply(200, {"access_token": "LONG-TOKEN" if kwargs["data"].get("grant_type") else "SHORT-TOKEN"})
        if url.endswith("/me/accounts"):
            return Reply(200, {"data": PAGES if pages is None else pages})
        raise AssertionError(url)

    monkeypatch.setattr(graph.httpx, "request", fake)
    return calls


class Instagram:
    """A pretend Instagram. It records each call and answers the way the Graph API does for a post."""

    def __init__(self, fail: str | None = None, permalink: str | None = PERMALINK, states: tuple = ("FINISHED",)) -> None:
        self.calls: list = []
        self.fail, self.permalink, self.states = fail, permalink, list(states)
        self.image_url = self.picture = None

    def __call__(self, method, url, **kwargs):
        path = url.removeprefix(graph.GRAPH)
        self.calls.append((method, path, kwargs))
        if (method, path) == ("POST", "/ig9/media"):
            if self.fail == "create":
                return Reply(400, {"error": {"message": "The image could not be read"}})
            self.image_url = kwargs["data"]["image_url"]
            # What Instagram does next: fetch the picture from the public address it was given.
            self.picture = instagram_publish.fetch(self.image_url.rsplit("/", 1)[1].removesuffix(".jpg"))
            return Reply(200, {"id": "c1"})
        if (method, path) == ("GET", "/c1"):
            return Reply(200, {"status_code": self.states.pop(0) if len(self.states) > 1 else self.states[0]})
        if (method, path) == ("POST", "/ig9/media_publish"):
            return Reply(400, {"error": {"message": "Publishing failed"}}) if self.fail == "publish" else Reply(200, {"id": "m1"})
        if (method, path) == ("GET", "/m1"):
            return Reply(200, {"permalink": self.permalink}) if self.permalink else Reply(400, {"error": {"message": "no link"}})
        raise AssertionError((method, path))

    @property
    def paths(self) -> list[str]:
        return [f"{method} {path}" for method, path, _ in self.calls]


def go_live(monkeypatch: pytest.MonkeyPatch, **meta) -> Instagram:
    """Switches real posting on, with a public address for the picture, and a pretend Instagram."""
    monkeypatch.setenv("INSTAGRAM_DRY_RUN", "false")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    monkeypatch.setattr(instagram_publish.time, "sleep", lambda seconds: None)
    pretend = Instagram(**meta)
    monkeypatch.setattr(graph.httpx, "request", pretend)
    return pretend


def start(client: TestClient, popup: bool = False) -> str:
    """Presses Log in on the page and returns the state that Meta will send back."""
    url = client.post("/studio/connect/instagram/login", json={"popup": popup}, headers=ANN).json()["url"]
    return parse_qs(urlparse(url).query)["state"][0]


def callback(client: TestClient, **params):
    return client.get("/oauth/meta/callback", params=params, follow_redirects=False)


def stored() -> list[m.StudioConnection]:
    with Session(app.state.get_engine()) as s:
        return list(s.scalars(select(m.StudioConnection)))


def posts() -> list[m.StudioPost]:
    with Session(app.state.get_engine()) as s:
        return list(s.scalars(select(m.StudioPost)))


def log_in(company: str = "a") -> None:
    found = {"account_id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "avatar_url": AVATAR,
             "page_id": "p2", "page_name": "AD.Agent", "token": "PAGE-TOKEN"}
    with Session(app.state.get_engine()) as s:
        instagram_login.save(s, company, "ann", found)


def post(client: TestClient, vid: int, text: str, confirm: bool = True, image: str | None = None, who=ANN):
    body = {"caption": text, "confirm": confirm, **({"image": image} if image else {})}
    return client.post(f"/studio/connect/instagram/ads/{vid}/post", json=body, headers=who)


def written(client: TestClient) -> str:
    return client.get("/studio/connect/instagram/ads", headers=ANN).json()[0]["written"]


# the login address and the one-time state

def test_the_login_address_carries_the_app_id_and_a_state_but_never_the_secret() -> None:
    url = instagram_login.login_url("a", "ann")
    parsed, query = urlparse(url), parse_qs(urlparse(url).query)
    assert (parsed.netloc, parsed.path) == ("www.facebook.com", "/v21.0/dialog/oauth")
    assert query["client_id"] == ["app-id-123"] and query["redirect_uri"] == ["http://api.test/oauth/meta/callback"]
    assert "instagram_content_publish" in query["scope"][0] and query["state"][0].startswith("instagram:")
    assert "app-secret-xyz" not in url


def test_login_needs_the_meta_credentials(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("META_APP_ID", "META_APP_SECRET"):
        monkeypatch.delenv(name)
    response = client.post("/studio/connect/instagram/login", headers=ANN)
    assert response.status_code == 409 and "META_APP_ID and META_APP_SECRET" in response.json()["detail"]
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert (status["configured"], status["missing"]) == (False, ["META_APP_ID", "META_APP_SECRET"])


def test_a_state_works_once_and_only_if_we_issued_it(monkeypatch: pytest.MonkeyPatch) -> None:
    state = instagram_login.new_state("a", "ann")
    assert instagram_login.take_state(state) == ("a", "ann", False)
    assert instagram_login.take_state(state) is None  # used
    assert instagram_login.take_state(instagram_login.new_state("a", "ann", popup=True)) == ("a", "ann", True)
    for forged in (None, "", "instagram", "instagram:forged", "facebook:abc"):
        assert instagram_login.take_state(forged) is None
    monkeypatch.setattr(instagram_login, "STATE_SECONDS", -1)
    assert instagram_login.take_state(instagram_login.new_state("a", "ann")) is None  # expired


# trading the code for the Page, and why it can fail

def test_the_exchange_finds_the_page_the_name_and_the_picture_and_keeps_the_secret_out_of_every_address(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_meta(monkeypatch)
    found = instagram_login.exchange("CODE")
    assert found == {"account_id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "avatar_url": AVATAR,
                     "page_id": "p2", "page_name": "AD.Agent", "token": "PAGE-TOKEN"}
    assert all("secret" not in url and "TOKEN" not in url for _method, url, _kw in calls)
    assert calls[0][2]["data"]["client_secret"] == "app-secret-xyz" and calls[0][2]["data"]["code"] == "CODE"
    assert calls[2][2]["headers"] == {"Authorization": "Bearer LONG-TOKEN"}


@pytest.mark.parametrize("picture", ["http://insecure.example/a.jpg", "javascript:alert(1)", "data:image/png;base64,AAAA", None, 7])
def test_only_a_plain_https_picture_is_kept(monkeypatch: pytest.MonkeyPatch, picture) -> None:
    account = {"id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "profile_picture_url": picture}
    fake_meta(monkeypatch, pages=[{**PAGES[1], "instagram_business_account": account}])
    assert instagram_login.exchange("CODE")["avatar_url"] == ""


def test_a_missing_name_falls_back_to_the_username(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], "instagram_business_account": {"id": "ig9", "username": "ad_agent_demo"}}])
    assert instagram_login.exchange("CODE")["name"] == "ad_agent_demo"


@pytest.mark.parametrize("pages, message", [
    ([PAGES[0]], "was not found"),
    ([{"id": "p2", "name": "ad.agent", "access_token": "T"}], "Instagram is not linked"),
    ([], "was not found"),
])
def test_the_exchange_explains_a_missing_page_or_a_missing_instagram_link(monkeypatch: pytest.MonkeyPatch, pages, message) -> None:
    fake_meta(monkeypatch, pages=pages)
    with pytest.raises(instagram_login.LoginError, match=message):
        instagram_login.exchange("CODE")


def test_the_page_name_is_matched_without_regard_to_case(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], "name": "ad.agent"}])
    assert instagram_login.exchange("CODE")["page_id"] == "p2"


def test_a_refusal_from_meta_shows_its_reason_and_a_network_failure_shows_no_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, status=400, body={"error": {"message": "Invalid verification code format."}})
    with pytest.raises(instagram_login.LoginError, match="Invalid verification code") as refused:
        instagram_login.exchange("CODE")
    assert "app-secret-xyz" not in str(refused.value)

    def down(*args, **kwargs):
        raise httpx.ConnectError("secret detail")

    monkeypatch.setattr(graph.httpx, "request", down)
    with pytest.raises(instagram_login.LoginError, match="Could not reach Facebook") as failed:
        instagram_login.exchange("CODE")
    assert "secret detail" not in str(failed.value)


# the callback, with real state, through the API

def test_a_login_that_took_over_the_page_is_stored_encrypted_and_sends_the_browser_back(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch)
    response = callback(client, code="CODE", state=start(client))
    assert response.status_code == 303 and response.headers["location"] == "http://front.test/connect?connected=instagram"
    [row] = stored()
    assert (row.company_id, row.account_id, row.username, row.name, row.page_name, row.connected_by) == ("a", "ig9", "ad_agent_demo", "AD_Agent", "AD.Agent", "ann")
    assert row.avatar_url == AVATAR
    assert "PAGE-TOKEN" not in row.token and SecretBox.from_env().decrypt(row.token) == "PAGE-TOKEN"

    status = client.get("/studio/connect/instagram", headers=ANN)
    assert status.json()["connected"] is True and status.json()["account"]["name"] == "AD_Agent"
    assert status.json()["account"]["avatar_url"] == AVATAR
    assert "TOKEN" not in status.text and "token" not in status.json()["account"]


def test_a_login_in_a_popup_answers_with_a_page_that_reports_back_and_closes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch)
    response = callback(client, code="CODE", state=start(client, popup=True))
    assert response.status_code == 200 and "location" not in response.headers
    assert 'data-ok="1"' in response.text and 'data-origin="http://front.test"' in response.text
    assert "You can close this window." in response.text and "TOKEN" not in response.text
    assert len(stored()) == 1


def test_the_popup_page_runs_only_its_own_fixed_script(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch)
    response = callback(client, code="CODE", state=start(client, popup=True))
    [script] = re.findall(r"<script>(.*?)</script>", response.text, re.S)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = response.headers["content-security-policy"]
    assert f"script-src 'sha256-{digest}'" in policy and "default-src 'none'" in policy
    assert response.headers["cache-control"] == "no-store"


def test_a_failed_popup_login_shows_its_reason_escaped_and_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, status=400, body={"error": {"message": '<b onmouseover="x()">boom</b>'}})
    response = callback(client, code="CODE", state=start(client, popup=True))
    assert response.status_code == 200 and 'data-ok="0"' in response.text and "Instagram login failed" in response.text
    assert "<b onmouseover" not in response.text and "&lt;b onmouseover" in response.text
    assert stored() == []


def test_the_same_state_cannot_be_replayed_and_a_forged_one_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch)
    state = start(client)
    assert callback(client, code="CODE", state=state).status_code == 303
    for again in (state, "instagram:forged"):
        response = callback(client, code="CODE", state=again)
        assert response.status_code == 200 and "Instagram: callback received (not verified)" in response.text
    assert len(stored()) == 1


def test_a_login_that_fails_comes_back_with_the_reason_and_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[PAGES[0]])
    location = callback(client, code="CODE", state=start(client)).headers["location"]
    assert location.startswith("http://front.test/connect?error=")
    assert "was not found" in unquote(parse_qs(urlparse(location).query)["error"][0])
    assert stored() == []


def test_a_cancelled_login_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_meta(monkeypatch)
    location = callback(client, error="access_denied", state=start(client)).headers["location"]
    assert "cancelled" in unquote(parse_qs(urlparse(location).query)["error"][0])
    popup = callback(client, error="access_denied", state=start(client, popup=True))
    assert "cancelled" in popup.text and 'data-ok="0"' in popup.text
    assert stored() == [] and calls == []


def test_the_login_is_kept_per_company_and_can_be_removed(client: TestClient) -> None:
    log_in("a")
    assert client.get("/studio/connect/instagram", headers=ANN).json()["connected"] is True
    assert client.get("/studio/connect/instagram", headers={"x-company-id": "b", "x-user": "eve"}).json()["connected"] is False
    assert client.delete("/studio/connect/instagram", headers=ANN).json()["connected"] is False
    assert stored() == []


def test_the_accounts_list_shows_instagram_connected_after_the_login(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("META_APP_ID", "META_APP_SECRET"):
        monkeypatch.delenv(name)
    instagram = {a["platform"]: a for a in client.get("/studio/accounts", headers=ANN).json()}["instagram"]
    assert instagram["connected"] is False
    log_in()
    instagram = {a["platform"]: a for a in client.get("/studio/accounts", headers=ANN).json()}["instagram"]
    assert (instagram["connected"], instagram["account_id"], instagram["details"]["Logged in as"]) == (True, "ig9", "@ad_agent_demo")


# captions

def test_the_caption_is_the_ads_own_words_in_every_language_plus_a_few_tags() -> None:
    text = caption.make(CONTENT, "banking_finance", "Mobile phone parts")
    for part in ("Fast air freight", "Ship electronics in two days.", "WhatsApp us", "விரைவான சரக்கு", "எங்களை அழைக்கவும்"):
        assert part in text
    assert text.endswith("#BankingFinance #MobilePhoneParts") and len(text) < 2200


def test_a_product_with_no_latin_letters_adds_no_empty_tag() -> None:
    assert caption.make(CONTENT, "electronics", "மின்னணு").endswith("#Electronics")


def test_only_approved_ads_are_listed_with_the_caption_they_would_get(client: TestClient) -> None:
    make(client, product="Draft only")
    vid = approved(client, product="Laptops")
    [item] = client.get("/studio/connect/instagram/ads", headers=ANN).json()
    assert (item["version_id"], item["product"], item["status"], item["link"]) == (vid, "Laptops", "waiting", None)
    assert item["caption"] == item["written"] and "#Laptops" in item["caption"] and item["language"] == "english"


# the caption limits and the claims an edit may not make

@pytest.mark.parametrize("text, problem", [
    ("", "The caption is empty"),
    ("   \n  ", "The caption is empty"),
    ("x" * 2201, "allows 2200 characters"),
    (" ".join(f"#tag{i}" for i in range(31)), "allows 30 hashtags"),
])
def test_a_caption_must_follow_instagrams_limits(client: TestClient, text: str, problem: str) -> None:
    log_in()
    vid = approved(client)
    response = post(client, vid, text)
    assert response.status_code == 422 and problem in response.json()["detail"]
    assert posts() == []


@pytest.mark.parametrize("claim", ["Cheapest in town!", "A guaranteed result.", "Only 5 left, hurry, limited stock", "The best in India"])
def test_an_edit_cannot_add_a_claim_the_ad_itself_may_not_make(client: TestClient, claim: str) -> None:
    log_in()
    vid = approved(client)
    response = post(client, vid, written(client) + "\n" + claim)
    assert response.status_code == 422 and "claim an ad may not make" in response.json()["detail"]
    assert posts() == [] and response.json()["detail"].count(claim) == 0


# posting one approved ad (a dry run)

def test_posting_needs_the_login_first(client: TestClient) -> None:
    vid = approved(client)
    response = post(client, vid, written(client))
    assert response.status_code == 409 and response.json()["detail"] == "Log in to Instagram first"
    assert posts() == []


def test_posting_needs_the_confirmation_and_does_nothing_without_it(client: TestClient, caplog) -> None:
    log_in()
    vid = approved(client)
    with caplog.at_level("INFO", logger="social.dryrun"):
        response = post(client, vid, written(client), confirm=False)
        missing = client.post(f"/studio/connect/instagram/ads/{vid}/post", json={"caption": written(client)}, headers=ANN)
    assert response.status_code == 409 and response.json()["detail"] == "Confirm the post first"
    assert missing.status_code == 409
    assert posts() == [] and "nothing posted" not in caplog.text


def test_a_confirmed_post_logs_the_caption_once_and_posts_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    def no_network(*args, **kwargs):
        raise AssertionError("something tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    log_in()
    vid = approved(client)
    text = written(client)
    with caplog.at_level("INFO", logger="social.dryrun"):
        response = post(client, vid, text)
    item = response.json()
    assert response.status_code == 200
    assert (item["status"], item["link"], item["error"], item["caption"]) == ("dry_run", None, None, text)
    assert caplog.text.count("nothing posted") == 1

    ad = client.get("/studio/ads", headers=ANN).json()[0]
    [row] = version(ad)["posts"]
    assert (row["platform"], row["status"], row["link"]) == ("instagram_feed", "dry_run", None)
    assert row["payload"]["text"] == text and row["payload"]["version_id"] == vid

    again = post(client, vid, text)
    assert again.status_code == 409 and "already sent" in again.json()["detail"]
    assert len(posts()) == 1


def test_the_edited_caption_is_the_one_that_is_posted(client: TestClient, caplog) -> None:
    log_in()
    vid = approved(client)
    original = written(client)
    edited = original + "\nVisit our store today."
    with caplog.at_level("INFO", logger="social.dryrun"):
        item = post(client, vid, f"  {edited}  \n").json()
    assert item["status"] == "dry_run" and item["caption"] == edited and item["written"] == original
    assert "Visit our store today." in caplog.text
    [row] = posts()
    assert row.payload["text"] == edited
    listed = client.get("/studio/connect/instagram/ads", headers=ANN).json()[0]
    assert (listed["caption"], listed["written"], listed["status"]) == (edited, original, "dry_run")


def test_only_the_approved_current_version_can_be_posted(client: TestClient) -> None:
    log_in()
    draft = version(make(client, product="Draft only"))["version_id"]
    response = post(client, draft, written_for_draft(client, draft))
    assert response.status_code == 409 and "approved" in response.json()["detail"]
    assert posts() == []


def written_for_draft(client: TestClient, vid: int) -> str:
    with Session(app.state.get_engine()) as s:
        version_row = s.get(m.StudioVersion, vid)
        ad = s.get(m.StudioAd, version_row.ad_id)
        return caption.make(version_row.content, ad.domain, ad.product)


def test_another_company_cannot_post_my_ad(client: TestClient) -> None:
    log_in("a")
    log_in("b")
    vid = approved(client)
    response = post(client, vid, written(client), who=OTHER)
    assert response.status_code == 404 and posts() == []


def test_the_normal_post_button_uses_the_same_caption_for_instagram(client: TestClient) -> None:
    vid = approved(client)
    wanted = written(client)
    response = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"]}, headers=ANN)
    assert version(response.json())["posts"][0]["payload"]["text"] == wanted


# real posting: switched on with INSTAGRAM_DRY_RUN=false

@pytest.mark.parametrize("value, dry", [(None, True), ("", True), ("true", True), ("yes", True), ("garbage", True),
                                        ("false", False), ("FALSE", False), (" 0 ", False), ("no", False), ("off", False)])
def test_only_an_explicit_false_turns_real_posting_on(monkeypatch: pytest.MonkeyPatch, value, dry: bool) -> None:
    if value is not None:
        monkeypatch.setenv("INSTAGRAM_DRY_RUN", value)
    assert instagram_publish.dry_run() is dry
    assert adapters.is_dry_run("instagram_feed") is dry
    assert adapters.is_dry_run("facebook_page") is True  # no other platform can post for real


@pytest.mark.parametrize("base, problem", [
    ("", "PUBLIC_BASE_URL is not set"),
    ("ftp://example.com", "not a web address"),
    ("not a url", "not a web address"),
    ("http://localhost:8000", "not localhost"),
    ("http://127.0.0.1:8000", "not localhost"),
    ("http://192.168.1.5", "not localhost"),
    ("http://10.0.0.8", "not localhost"),
    ("http://my-pc.local", "not localhost"),
])
def test_a_real_post_needs_an_address_instagram_can_reach(monkeypatch: pytest.MonkeyPatch, base: str, problem: str) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", base)
    assert problem in instagram_publish.problems()[0]


def test_a_public_address_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    for base in ("https://abc.ngrok-free.app", "https://abc.ngrok-free.app/", "http://8.8.4.4:8000"):
        monkeypatch.setenv("PUBLIC_BASE_URL", base)
        assert instagram_publish.problems() == []


def test_the_status_says_what_a_real_post_is_missing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/studio/connect/instagram", headers=ANN).json()["dry_run"] is True
    monkeypatch.setenv("INSTAGRAM_DRY_RUN", "false")
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert status["dry_run"] is False and status["live_problems"] == ["PUBLIC_BASE_URL is not set"]
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    assert client.get("/studio/connect/instagram", headers=ANN).json()["live_problems"] == []


@pytest.mark.parametrize("image, problem", [
    (None, "The picture is missing"),
    ("not base64 !!", "not valid"),
    (base64.b64encode(b"GIF89a-not-a-jpeg").decode(), "only JPEG"),
    (base64.b64encode(b"\xff\xd8\xff" + b"x" * (8 * 1024 * 1024)).decode(), "over 8 MB"),
])
def test_a_real_post_needs_a_proper_jpeg(client: TestClient, monkeypatch: pytest.MonkeyPatch, image, problem: str) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client)
    response = post(client, vid, written(client), image=image)
    assert response.status_code == 422 and problem in response.json()["detail"]
    assert posts() == [] and pretend.calls == []


def test_a_real_post_publishes_the_picture_and_the_caption_and_returns_the_link(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client)
    text = written(client) + "\nVisit our store today."
    with caplog.at_level("DEBUG"):
        response = post(client, vid, text, image="data:image/jpeg;base64," + IMAGE)
    item = response.json()
    assert (item["status"], item["link"], item["error"], item["caption"]) == ("posted", PERMALINK, None, text)
    assert pretend.paths == ["POST /ig9/media", "GET /c1", "POST /ig9/media_publish", "GET /m1"]

    create = pretend.calls[0][2]
    assert create["data"]["caption"] == text
    assert re.fullmatch(r"https://public\.example/public/instagram/[A-Za-z0-9_-]{43}\.jpg", create["data"]["image_url"])
    assert pretend.picture == JPEG  # Instagram could fetch the picture while the post was made
    assert instagram_publish.fetch(pretend.image_url.rsplit("/", 1)[1].removesuffix(".jpg")) is None  # and it is gone afterwards
    assert pretend.calls[2][2]["data"] == {"creation_id": "c1"}

    for _method, path, kwargs in pretend.calls:  # the token travels only in a header
        assert kwargs["headers"] == {"Authorization": "Bearer PAGE-TOKEN"}
        assert "TOKEN" not in path and "TOKEN" not in str(kwargs.get("data", "")) and "TOKEN" not in str(kwargs.get("params", ""))
    assert "PAGE-TOKEN" not in response.text and "PAGE-TOKEN" not in caplog.text
    [row] = posts()
    assert (row.status, row.link, row.attempts, row.payload["text"]) == ("posted", PERMALINK, 1, text) and "PAGE-TOKEN" not in str(row.payload)


def test_a_real_post_waits_until_instagram_has_the_picture(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, states=("IN_PROGRESS", "IN_PROGRESS", "FINISHED"))
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client), image=IMAGE).json()["status"] == "posted"
    assert pretend.paths.count("GET /c1") == 3 and pretend.paths.index("POST /ig9/media_publish") > pretend.paths.index("GET /c1")


def test_a_picture_instagram_cannot_use_is_a_failure_and_nothing_is_published(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, states=("ERROR",))
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert item["status"] == "failed" and "could not use the picture" in item["error"] and item["link"] is None
    assert "POST /ig9/media_publish" not in pretend.paths


def test_a_refusal_from_instagram_is_shown_and_the_post_is_tried_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, fail="create")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert item["status"] == "failed" and "The image could not be read" in item["error"] and "PAGE-TOKEN" not in item["error"]
    assert pretend.paths == ["POST /ig9/media"]  # no retry: a second try could post it twice
    assert posts()[0].attempts == 1


def test_a_failed_real_post_can_be_tried_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    go_live(monkeypatch, fail="create")
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client), image=IMAGE).json()["status"] == "failed"
    go_live(monkeypatch)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert (item["status"], item["link"], item["error"]) == ("posted", PERMALINK, None)
    assert len(posts()) == 1


def test_a_post_that_went_out_without_a_link_is_not_posted_twice(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, permalink=None)
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert (item["status"], item["link"], item["error"]) == ("posted", None, None)
    assert pretend.paths.count("POST /ig9/media_publish") == 1
    assert post(client, vid, written(client), image=IMAGE).status_code == 409


def test_a_real_post_without_a_public_address_says_so_and_sends_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    monkeypatch.delenv("PUBLIC_BASE_URL")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert item["status"] == "failed" and item["error"] == "PUBLIC_BASE_URL is not set"
    assert pretend.calls == []


def test_a_dry_run_can_be_posted_for_real_later(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client)).json()["status"] == "dry_run"
    assert post(client, vid, written(client)).status_code == 409  # still a dry run: already logged
    go_live(monkeypatch)
    item = post(client, vid, written(client), image=IMAGE).json()
    assert (item["status"], item["link"]) == ("posted", PERMALINK) and len(posts()) == 1
    assert post(client, vid, written(client), image=IMAGE).status_code == 409  # a real post is final


def test_a_real_post_cannot_be_scheduled_and_the_other_post_button_cannot_make_one(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    vid = approved(client)
    later = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"], "schedule_at": "2999-01-01T09:00:00Z"}, headers=ANN)
    assert later.status_code == 422 and "cannot be scheduled" in later.json()["detail"]
    now = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"]}, headers=ANN)
    assert version(now.json())["posts"][0]["status"] == "failed" and "Connect page" in version(now.json())["posts"][0]["error"]
    assert pretend.calls == []


# the one public address

def test_the_staged_picture_is_served_to_whoever_has_its_name_until_it_is_dropped_or_expires(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    name = instagram_publish.stage(JPEG)
    found = client.get(f"/public/instagram/{name}.jpg")
    assert found.status_code == 200 and found.content == JPEG and found.headers["content-type"] == "image/jpeg"
    assert found.headers["cache-control"] == "no-store" and found.headers["x-content-type-options"] == "nosniff"
    assert client.head(f"/public/instagram/{name}.jpg").status_code == 200
    assert client.get("/public/instagram/not-a-staged-name.jpg").status_code == 404
    instagram_publish.drop(name)
    assert client.get(f"/public/instagram/{name}.jpg").status_code == 404
    monkeypatch.setattr(instagram_publish, "IMAGE_SECONDS", -1)
    assert client.get(f"/public/instagram/{instagram_publish.stage(JPEG)}.jpg").status_code == 404  # expired


def test_staged_names_cannot_be_guessed_and_old_ones_are_swept(monkeypatch: pytest.MonkeyPatch) -> None:
    names = {instagram_publish.stage(JPEG) for _ in range(50)}
    assert len(names) == 50 and all(re.fullmatch(r"[A-Za-z0-9_-]{43}", n) for n in names)
    instagram_publish._images.clear()
    monkeypatch.setattr(instagram_publish, "IMAGE_SECONDS", -1)
    instagram_publish.stage(JPEG)
    instagram_publish.stage(JPEG)  # staging sweeps what has expired
    monkeypatch.setattr(instagram_publish, "IMAGE_SECONDS", 900)
    instagram_publish.stage(JPEG)
    assert len(instagram_publish._images) == 1
