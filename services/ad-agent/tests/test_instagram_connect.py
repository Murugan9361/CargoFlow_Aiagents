"""Instagram login, the caption and details, and posting one approved ad. Meta's and Instagram's answers are simulated."""
import base64
import hashlib
import logging
import re
import socket
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import app
from app.social import adapters, caption, graph, instagram_login, instagram_publish
from app.studio import data, service
from app.studio import models as m
from cargoflow_shared.keystore import SecretBox
from test_drafts import client  # noqa: F401
from test_google_business import ROOT, _tracked_files
from test_studio_flow import ANN, OTHER, approved, make, version

AVATAR = "https://scontent.example/ad_agent_demo.jpg"
PAGES = [
    {"id": "p1", "name": "Other Page", "access_token": "OTHER-TOKEN"},
    {"id": "p2", "name": "AD.Agent", "access_token": "PAGE-TOKEN",
     "instagram_business_account": {"id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "profile_picture_url": AVATAR}},
]
PLACE = {"city": "Chennai", "country": "India", "street": "1 Main Road", "latitude": 13.08, "longitude": 80.27}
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
EXPIRED = "Please connect Instagram again"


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
    monkeypatch.delenv("POST_MODE", raising=False)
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
    """A pretend Instagram. It records each call and answers the way the Graph API does for a post.

    `fail` picks what goes wrong: create (the picture is refused), expired (the login is no longer valid, with Meta's
    error `code`), publish (a refusal), lost (no answer to the publishing call), server (a server error on it).
    """

    def __init__(self, fail: str | None = None, permalink: str | None = PERMALINK, states: tuple = ("FINISHED",), code: int = 190) -> None:
        self.calls: list = []
        self.fail, self.permalink, self.states, self.code = fail, permalink, list(states), code
        self.image_url = self.picture = None

    def __call__(self, method, url, **kwargs):
        path = url.removeprefix(graph.GRAPH)
        self.calls.append((method, path, kwargs))
        if (method, path) == ("POST", "/ig9/media"):
            if self.fail == "expired":
                return Reply(400, {"error": {"message": "Error validating access token: Session has expired", "code": self.code}})
            if self.fail == "create":
                return Reply(400, {"error": {"message": "The image could not be read"}})
            self.image_url = kwargs["data"]["image_url"]
            # What Instagram does next: fetch the picture from the public address it was given.
            self.picture = instagram_publish.fetch(self.image_url.rsplit("/", 1)[1].removesuffix(".jpg"))
            return Reply(200, {"id": "c1"})
        if (method, path) == ("GET", "/c1"):
            return Reply(200, {"status_code": self.states.pop(0) if len(self.states) > 1 else self.states[0]})
        if (method, path) == ("POST", "/ig9/media_publish"):
            if self.fail == "lost":
                raise httpx.ReadTimeout("no answer in time")
            if self.fail == "server":
                return Reply(500, {"error": {"message": "An unexpected error has occurred", "code": 2}})
            return Reply(400, {"error": {"message": "Publishing failed"}}) if self.fail == "publish" else Reply(200, {"id": "m1"})
        if (method, path) == ("GET", "/m1"):
            return Reply(200, {"permalink": self.permalink}) if self.permalink else Reply(400, {"error": {"message": "no link"}})
        raise AssertionError((method, path))

    @property
    def paths(self) -> list[str]:
        return [f"{method} {path}" for method, path, _ in self.calls]

    @property
    def created(self) -> dict:
        """What was sent to make the media container: the picture's address, the caption and the rest."""
        return next(kwargs["data"] for method, path, kwargs in self.calls if (method, path) == ("POST", "/ig9/media"))


def go_live(monkeypatch: pytest.MonkeyPatch, **meta) -> Instagram:
    """Switches real posting on, with a public https address for the picture, and a pretend Instagram."""
    monkeypatch.setenv("POST_MODE", "live")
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


def log_in(company: str = "a", place: dict | None = None) -> None:
    found = {"account_id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "avatar_url": AVATAR,
             "page_id": "p2", "page_name": "AD.Agent", "token": "PAGE-TOKEN",
             **({"location_id": "p2", "location_name": "AD.Agent, Chennai, India"} if place else {})}
    with Session(app.state.get_engine()) as s:
        instagram_login.save(s, company, "ann", found)


def post(client: TestClient, vid: int, text: str, confirm: bool = True, image: str | None = None, who=ANN, language: str | None = None):
    body = {"caption": text, "confirm": confirm, **({"image": image} if image else {}), **({"language": language} if language else {})}
    return client.post(f"/studio/connect/instagram/versions/{vid}/post", json=body, headers=who)


def details(client: TestClient, vid: int, language: str | None = None, who=ANN):
    return client.get(f"/studio/connect/instagram/versions/{vid}", params={"language": language} if language else {}, headers=who)


def written(client: TestClient, vid: int, language: str | None = None) -> str:
    return details(client, vid, language).json()["written"]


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
                     "page_id": "p2", "page_name": "AD.Agent", "token": "PAGE-TOKEN", "location_id": "", "location_name": ""}
    assert all("secret" not in url and "TOKEN" not in url for _method, url, _kw in calls)
    assert calls[0][2]["data"]["client_secret"] == "app-secret-xyz" and calls[0][2]["data"]["code"] == "CODE"
    assert calls[2][2]["headers"] == {"Authorization": "Bearer LONG-TOKEN"}
    assert "location" in calls[2][2]["params"]["fields"]  # the Page's location is asked for, and used only if it is set


@pytest.mark.parametrize("picture", ["http://insecure.example/a.jpg", "javascript:alert(1)", "data:image/png;base64,AAAA", None, 7])
def test_only_a_plain_https_picture_is_kept(monkeypatch: pytest.MonkeyPatch, picture) -> None:
    account = {"id": "ig9", "username": "ad_agent_demo", "name": "AD_Agent", "profile_picture_url": picture}
    fake_meta(monkeypatch, pages=[{**PAGES[1], "instagram_business_account": account}])
    assert instagram_login.exchange("CODE")["avatar_url"] == ""


def test_a_missing_name_falls_back_to_the_username(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], "instagram_business_account": {"id": "ig9", "username": "ad_agent_demo"}}])
    assert instagram_login.exchange("CODE")["name"] == "ad_agent_demo"


@pytest.mark.parametrize("pages, message", [
    ([PAGES[0]], "was not found for this login"),
    ([], "manages no Page"),
])
def test_the_exchange_explains_a_missing_page(monkeypatch: pytest.MonkeyPatch, pages, message) -> None:
    fake_meta(monkeypatch, pages=pages)
    with pytest.raises(instagram_login.LoginError, match=message) as refused:
        instagram_login.exchange("CODE")
    assert "Business or Creator Instagram account" in str(refused.value)


@pytest.mark.parametrize("account", [None, {}])
def test_an_account_that_is_not_business_or_creator_is_refused_with_a_clear_message(monkeypatch: pytest.MonkeyPatch, account) -> None:
    page = {"id": "p2", "name": "ad.agent", "access_token": "T", **({"instagram_business_account": account} if account is not None else {})}
    fake_meta(monkeypatch, pages=[page])
    with pytest.raises(instagram_login.LoginError) as refused:
        instagram_login.exchange("CODE")
    assert str(refused.value) == ("The Facebook Page ad.agent has no Business or Creator Instagram account linked to it. "
                                  "Switch the Instagram account to a Business or Creator account, link it to the Page, then connect again")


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


# the Page's location: used when the Page has one, and never guessed

def test_the_pages_location_is_kept_when_the_page_sets_one(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], "location": PLACE}])
    found = instagram_login.exchange("CODE")
    assert (found["location_id"], found["location_name"]) == ("p2", "AD.Agent, Chennai, India")


@pytest.mark.parametrize("place", [None, {}, "Chennai", {"country": "India"}, {"city": "", "street": None}, {"latitude": 13.0}, 7])
def test_a_page_that_does_not_say_where_it_is_has_no_location(monkeypatch: pytest.MonkeyPatch, place) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], **({} if place is None else {"location": place})}])
    found = instagram_login.exchange("CODE")
    assert (found["location_id"], found["location_name"]) == ("", "")


def test_a_map_point_alone_is_a_location(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{**PAGES[1], "location": {"latitude": 13.0, "longitude": 80.0}}])
    assert instagram_login.exchange("CODE")["location_id"] == "p2"


# the popup login, with real state, through the API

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


def test_a_login_in_a_popup_saves_the_token_encrypted_and_shows_the_account_name(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    fake_meta(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        response = callback(client, code="CODE", state=start(client, popup=True))
        status = client.get("/studio/connect/instagram", headers=ANN)
    assert response.status_code == 200 and "location" not in response.headers
    assert 'data-ok="1"' in response.text and 'data-origin="http://front.test"' in response.text
    assert "You can close this window." in response.text and "TOKEN" not in response.text
    [row] = stored()
    assert "PAGE-TOKEN" not in row.token and SecretBox.from_env().decrypt(row.token) == "PAGE-TOKEN"  # kept in the secrets store, encrypted
    assert status.json()["connected"] is True and status.json()["account"]["name"] == "AD_Agent"
    assert "TOKEN" not in status.text and "app-secret-xyz" not in status.text
    assert "TOKEN" not in caplog.text and "app-secret-xyz" not in caplog.text  # and never in a log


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


def test_a_popup_login_with_an_account_that_is_not_business_or_creator_says_so_and_stores_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_meta(monkeypatch, pages=[{"id": "p2", "name": "AD.Agent", "access_token": "PAGE-TOKEN"}])
    response = callback(client, code="CODE", state=start(client, popup=True))
    assert response.status_code == 200 and 'data-ok="0"' in response.text
    assert "no Business or Creator Instagram account linked" in response.text and "PAGE-TOKEN" not in response.text
    assert stored() == []
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert status["connected"] is False and status["account"] is None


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


def test_the_login_shows_the_pages_location_when_it_has_one_and_none_otherwise(client: TestClient) -> None:
    log_in("a", place=PLACE)
    assert client.get("/studio/connect/instagram", headers=ANN).json()["account"]["location"] == {"id": "p2", "name": "AD.Agent, Chennai, India"}
    log_in("a")  # a new login of a Page without a location replaces it
    assert client.get("/studio/connect/instagram", headers=ANN).json()["account"]["location"] is None


def test_the_accounts_list_shows_instagram_connected_after_the_login(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("META_APP_ID", "META_APP_SECRET"):
        monkeypatch.delenv(name)
    instagram = {a["platform"]: a for a in client.get("/studio/accounts", headers=ANN).json()}["instagram"]
    assert instagram["connected"] is False
    log_in()
    instagram = {a["platform"]: a for a in client.get("/studio/accounts", headers=ANN).json()}["instagram"]
    assert (instagram["connected"], instagram["account_id"], instagram["details"]["Logged in as"]) == (True, "ig9", "@ad_agent_demo")


# captions: made from the approved version, in the chosen language

def test_the_caption_is_the_ads_own_words_in_the_chosen_language() -> None:
    english = caption.make(CONTENT, "banking_finance", "Mobile phone parts")
    assert english["language"] == "english"
    assert english["caption"] == "Fast air freight\n\nShip electronics in two days.\n\nWhatsApp us"
    tamil = caption.make(CONTENT, "banking_finance", "Mobile phone parts", "tamil")
    assert tamil["caption"] == "விரைவான சரக்கு\n\nஇரண்டு நாட்களில்.\n\nஎங்களை அழைக்கவும்"
    assert "Fast air freight" not in tamil["caption"] and "விரைவான" not in english["caption"]


def test_a_tagline_is_part_of_the_caption_only_when_the_ad_has_one() -> None:
    copy = CONTENT["best"]["english"]
    for key in ("tagline", "subline"):
        content = {**CONTENT, "best": {**CONTENT["best"], "english": {**copy, key: "Two days, door to door"}}}
        assert caption.make(content, "logistics", "Cargo")["caption"] == (
            "Fast air freight\n\nTwo days, door to door\n\nShip electronics in two days.\n\nWhatsApp us")
    assert caption.make(CONTENT, "logistics", "Cargo")["caption"].count("\n\n") == 2  # no tagline: nothing is made up in its place


@pytest.mark.parametrize("domain, product, tags", [
    ("banking_finance", "Mobile phone parts", ["#MobilePhoneParts", "#BankingFinance", "#Mobile", "#Phone", "#Parts"]),
    ("electronics", "Laptops", ["#Laptops", "#Electronics", "#Laptop"]),
    ("construction", "Cement", ["#Cement", "#Construction", "#CementConstruction"]),
    ("agriculture_food", "Lentils", ["#Lentils", "#AgricultureFood", "#Agriculture", "#Food"]),
    ("electronics", "மின்னணு", ["#மின்னணு", "#Electronics", "#Electronic"]),
])
def test_the_hashtags_are_three_to_five_and_come_only_from_the_product_and_the_domain(domain: str, product: str, tags: list[str]) -> None:
    found = caption.hashtags(domain, product)
    assert found == tags and 3 <= len(found) <= 5 and len({t.casefold() for t in found}) == len(found)


def test_hashtags_never_exceed_five_or_repeat_and_are_empty_only_when_there_is_nothing_to_use() -> None:
    assert len(caption.hashtags("banking_finance", "a very long product name with many words in it")) == 5
    assert caption.hashtags("electronics", "Electronics")[0] == "#Electronics" and len(caption.hashtags("electronics", "Electronics")) >= 2
    assert caption.hashtags("", "!!!") == []


@pytest.mark.parametrize("where, value, expected", [
    ("cta_link", "https://shop.example/order", "https://shop.example/order"),
    ("link", "https://shop.example/a", "https://shop.example/a"),
    ("cta_link", "http://shop.example/insecure", None),
    ("cta_link", "javascript:alert(1)", None),
    ("cta_link", "https://has space.example", None),
    ("cta_link", 7, None),
])
def test_the_link_is_the_ads_own_call_to_action_link_and_only_a_secure_one(where: str, value, expected) -> None:
    copy = {**CONTENT["best"]["english"], where: value}
    content = {**CONTENT, "best": {**CONTENT["best"], "english": copy}}
    assert caption.make(content, "logistics", "Cargo")["link"] == expected


def test_the_link_can_also_be_written_in_the_button_text() -> None:
    copy = {**CONTENT["best"]["english"], "cta": "Order at https://shop.example/order."}
    content = {**CONTENT, "best": {**CONTENT["best"], "english": copy}}
    made = caption.make(content, "logistics", "Cargo")
    assert made["link"] == "https://shop.example/order"
    assert made["suffix"].count("https://shop.example/order") == 0  # it is in the caption already, so it is not added again
    assert caption.make(CONTENT, "logistics", "Cargo")["link"] is None and "http" not in caption.make(CONTENT, "logistics", "Cargo")["suffix"]


def test_a_link_that_is_not_in_the_caption_is_added_before_the_hashtags() -> None:
    copy = {**CONTENT["best"]["english"], "cta_link": "https://shop.example/order"}
    made = caption.make({**CONTENT, "best": {**CONTENT["best"], "english": copy}}, "electronics", "Laptops")
    assert made["suffix"] == "\n\nhttps://shop.example/order\n\n#Laptops #Electronics #Laptop"
    assert caption.final(made) == made["caption"] + made["suffix"]
    assert caption.final(made, "  My own words \n") == "My own words" + made["suffix"]


def test_the_alt_text_is_a_short_description_of_the_poster() -> None:
    assert caption.alt_text("Laptops", "Laptops for your team") == "Poster for Laptops: Laptops for your team"
    long = caption.alt_text("Laptops", "word " * 60)
    assert 95 <= len(long) <= 100 and long.endswith("…") and long.startswith("Poster for Laptops: word word")
    assert caption.make(CONTENT, "electronics", "Laptops")["alt_text"] == "Poster for Laptops: Fast air freight"


# the details the left panel shows before posting

def test_only_approved_ads_are_listed(client: TestClient) -> None:
    make(client, product="Draft only")
    vid = approved(client, product="Laptops")
    [item] = client.get("/studio/connect/instagram/ads", headers=ANN).json()
    assert (item["version_id"], item["product"], item["status"], item["languages"]) == (vid, "Laptops", "waiting", list(data.LANGUAGES))


def test_the_details_show_everything_the_post_will_have(client: TestClient) -> None:
    log_in()
    vid = approved(client, product="Laptops")
    ad = client.get("/studio/ads", headers=ANN).json()[0]
    english = version(ad)["content"]["best"]["english"]
    shown = details(client, vid).json()
    assert shown["language"] == "english" and shown["languages"] == list(data.LANGUAGES)
    assert english["headline"] in shown["caption"] and english["primary_text"] in shown["caption"] and english["cta"] in shown["caption"]
    assert shown["caption"] == shown["written"] and shown["limit"] == 2200
    assert shown["hashtags"] == ["#Laptops", "#Electronics", "#Laptop"] and shown["suffix"].endswith("#Laptops #Electronics #Laptop")
    assert shown["alt_text"] == caption.alt_text("Laptops", english["headline"]) and shown["alt_text"].startswith("Poster for Laptops: ")
    assert shown["link"] is None and shown["location"] is None  # the ad has no link, and the Page has no location
    assert (shown["status"], shown["connected"], shown["account"], shown["dry_run"]) == ("waiting", True, "AD_Agent", True)
    assert shown["live_problems"] == []
    assert (shown["post_id"], shown["post_link"], shown["error"]) == (None, None, None)
    assert len(shown["caption"] + shown["suffix"]) <= 2200


def test_the_details_use_the_chosen_language_and_the_pages_location(client: TestClient) -> None:
    log_in(place=PLACE)
    vid = approved(client)
    ad = client.get("/studio/ads", headers=ANN).json()[0]
    tamil = version(ad)["content"]["best"]["tamil"]
    shown = details(client, vid, "tamil").json()
    assert shown["language"] == "tamil" and tamil["headline"] in shown["caption"]
    assert version(ad)["content"]["best"]["english"]["headline"] not in shown["caption"]
    assert shown["location"] == {"id": "p2", "name": "AD.Agent, Chennai, India"}
    assert details(client, vid, "klingon").status_code == 422


def test_the_details_are_there_before_instagram_is_connected_and_say_so(client: TestClient) -> None:
    vid = approved(client)
    shown = details(client, vid).json()
    assert shown["connected"] is False and shown["account"] is None and shown["caption"]


def test_the_details_of_an_unapproved_version_are_refused(client: TestClient) -> None:
    draft = version(make(client, product="Draft only"))["version_id"]
    response = details(client, draft)
    assert response.status_code == 409 and "approved" in response.json()["detail"]


def test_another_company_cannot_see_my_ads_details(client: TestClient) -> None:
    vid = approved(client)
    assert details(client, vid, who=OTHER).status_code == 404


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


def test_the_caption_and_the_link_and_hashtags_together_may_fill_2200_characters_and_not_one_more(client: TestClient) -> None:
    log_in()
    vid = approved(client)
    room = 2200 - len(details(client, vid).json()["suffix"])
    assert post(client, vid, "x" * (room + 1)).status_code == 422
    item = post(client, vid, "x" * room).json()
    assert item["status"] == "dry_run" and len(item["caption"] + item["suffix"]) == 2200


@pytest.mark.parametrize("claim", ["Cheapest in town!", "A guaranteed result.", "Only 5 left, hurry, limited stock", "The best in India"])
def test_an_edit_cannot_add_a_claim_the_ad_itself_may_not_make(client: TestClient, claim: str) -> None:
    log_in()
    vid = approved(client)
    response = post(client, vid, written(client, vid) + "\n" + claim)
    assert response.status_code == 422 and "claim an ad may not make" in response.json()["detail"]
    assert posts() == [] and response.json()["detail"].count(claim) == 0


# posting one approved ad (a dry run, which is the default)

def test_posting_needs_the_login_first(client: TestClient) -> None:
    vid = approved(client)
    response = post(client, vid, written(client, vid))
    assert response.status_code == 409 and response.json()["detail"] == "Log in to Instagram first"
    assert posts() == []


def test_posting_needs_the_confirmation_and_does_nothing_without_it(client: TestClient, caplog) -> None:
    log_in()
    vid = approved(client)
    with caplog.at_level("INFO", logger="social.dryrun"):
        response = post(client, vid, written(client, vid), confirm=False)
        missing = client.post(f"/studio/connect/instagram/versions/{vid}/post", json={"caption": written(client, vid)}, headers=ANN)
    assert response.status_code == 409 and response.json()["detail"] == "Confirm the post first"
    assert missing.status_code == 409
    assert posts() == [] and "nothing posted" not in caplog.text


def test_a_confirmed_post_logs_the_full_payload_once_and_posts_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    def no_network(*args, **kwargs):
        raise AssertionError("something tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    log_in()
    vid = approved(client, product="Laptops")
    shown = details(client, vid).json()
    with caplog.at_level("INFO"):
        response = post(client, vid, shown["written"], image=IMAGE)
    item = response.json()
    assert response.status_code == 200
    assert (item["status"], item["post_link"], item["error"], item["caption"]) == ("dry_run", None, None, shown["written"])
    assert item["post_id"] == f"dry-run-instagram_feed-{vid}"

    dry = [r.getMessage() for r in caplog.records if r.name == "social.dryrun"]
    assert len(dry) == 1 and "nothing posted" in dry[0]
    for part in (shown["written"].splitlines()[0], "#Laptops #Electronics #Laptop", shown["alt_text"], '"location_id": null', '"language": "english"'):
        assert part in dry[0], part  # the whole payload is in the log

    ad = client.get("/studio/ads", headers=ANN).json()[0]
    [row] = version(ad)["posts"]
    assert (row["platform"], row["status"], row["link"]) == ("instagram_feed", "dry_run", None)
    payload = row["payload"]
    assert payload["text"] == shown["written"] + shown["suffix"] and payload["version_id"] == vid and payload["post_id"] == item["post_id"]
    assert (payload["alt_text"], payload["hashtags"], payload["location_id"], payload["link"]) == (shown["alt_text"], shown["hashtags"], None, None)

    again = post(client, vid, shown["written"])
    assert again.status_code == 409 and "already sent" in again.json()["detail"]
    assert len(posts()) == 1


def test_the_edited_caption_is_the_one_that_is_posted_followed_by_the_hashtags(client: TestClient, caplog) -> None:
    log_in()
    vid = approved(client)
    shown = details(client, vid).json()
    edited = shown["written"] + "\nVisit our store today."
    with caplog.at_level("INFO", logger="social.dryrun"):
        item = post(client, vid, f"  {edited}  \n").json()
    assert item["status"] == "dry_run" and item["caption"] == edited and item["written"] == shown["written"]
    assert "Visit our store today." in caplog.text
    [row] = posts()
    assert row.payload["text"] == edited + shown["suffix"] and row.payload["caption"] == edited
    listed = details(client, vid).json()  # after posting, the panel shows what went out
    assert (listed["caption"], listed["written"], listed["status"]) == (edited, shown["written"], "dry_run")
    assert listed["hashtags"] == shown["hashtags"] and listed["suffix"] == shown["suffix"]


def test_the_post_is_made_in_the_chosen_language(client: TestClient) -> None:
    log_in()
    vid = approved(client)
    tamil = written(client, vid, "tamil")
    item = post(client, vid, tamil, language="tamil").json()
    assert item["status"] == "dry_run" and item["language"] == "tamil" and item["caption"] == tamil
    [row] = posts()
    assert row.payload["language"] == "tamil" and row.payload["text"].startswith(tamil)
    assert post(client, approved(client, product="Phones"), "x", language="klingon").status_code == 422


def test_the_posts_location_is_the_pages_when_it_has_one(client: TestClient) -> None:
    log_in(place=PLACE)
    vid = approved(client)
    item = post(client, vid, written(client, vid)).json()
    assert item["location"] == {"id": "p2", "name": "AD.Agent, Chennai, India"}
    assert (posts()[0].payload["location_id"], posts()[0].payload["location"]) == ("p2", "AD.Agent, Chennai, India")


def test_the_location_is_skipped_when_the_page_has_none(client: TestClient) -> None:
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid)).json()
    assert item["status"] == "dry_run" and item["location"] is None
    assert (posts()[0].payload["location_id"], posts()[0].payload["location"]) == (None, None)  # no guess: no location


def test_only_the_approved_current_version_can_be_posted(client: TestClient) -> None:
    log_in()
    draft = version(make(client, product="Draft only"))["version_id"]
    response = post(client, draft, "A caption of my own")
    assert response.status_code == 409 and "approved" in response.json()["detail"]
    assert posts() == []


def test_an_edited_ad_cannot_be_posted_as_the_version_that_was_approved(client: TestClient) -> None:
    log_in()
    vid = approved(client)
    ad = client.get("/studio/ads", headers=ANN).json()[0]
    edit = {"language": "english", "headline": "Laptops for your team", "primary_text": "Talk to CargoFlow about Laptops.", "cta": "Message us"}
    new = version(client.post(f"/studio/ads/{ad['ad_id']}/edit", json=edit, headers=ANN).json())
    assert new["number"] == 2 and new["status"] == "draft"
    for refused in (vid, new["version_id"]):  # the old approval is gone, and the new version was never approved
        response = post(client, refused, "A caption of my own")
        assert response.status_code == 409 and "approved" in response.json()["detail"]
    assert posts() == []


def test_another_company_cannot_post_my_ad(client: TestClient) -> None:
    log_in("a")
    log_in("b")
    vid = approved(client)
    response = post(client, vid, written(client, vid), who=OTHER)
    assert response.status_code == 404 and posts() == []


def test_the_normal_post_button_makes_the_same_instagram_post(client: TestClient) -> None:
    vid = approved(client)
    shown = details(client, vid).json()
    response = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"]}, headers=ANN)
    payload = version(response.json())["posts"][0]["payload"]
    assert payload["text"] == shown["written"] + shown["suffix"] and payload["alt_text"] == shown["alt_text"]
    log_in()
    assert post(client, vid, shown["written"]).status_code == 409  # one post per version, whichever button made it


# POST_MODE: dry_run unless it says exactly live

@pytest.mark.parametrize("value, dry", [(None, True), ("", True), ("dry_run", True), ("true", True), ("yes", True), ("1", True),
                                        ("garbage", True), ("liv", True), ("live!", True), ("live", False), ("LIVE", False), (" Live ", False)])
def test_only_post_mode_live_turns_real_posting_on(monkeypatch: pytest.MonkeyPatch, value, dry: bool) -> None:
    if value is not None:
        monkeypatch.setenv("POST_MODE", value)
    assert instagram_publish.dry_run() is dry and instagram_publish.post_mode() == ("dry_run" if dry else "live")
    assert adapters.is_dry_run("instagram_feed") is dry
    assert adapters.is_dry_run("facebook_page") is True  # no other platform can post for real


@pytest.mark.parametrize("old", ["false", "0", "no", "off", "live"])
def test_the_old_switch_cannot_turn_real_posting_on(monkeypatch: pytest.MonkeyPatch, old: str) -> None:
    monkeypatch.setenv("INSTAGRAM_DRY_RUN", old)
    assert instagram_publish.dry_run() is True


@pytest.mark.parametrize("base, problem", [
    ("", "PUBLIC_BASE_URL is not set"),
    ("ftp://example.com", "not a web address"),
    ("not a url", "not a web address"),
    ("http://public.example", "must start with https://"),
    ("http://8.8.4.4:8000", "must start with https://"),
    ("https://localhost:8000", "not localhost"),
    ("https://127.0.0.1:8000", "not localhost"),
    ("https://192.168.1.5", "not localhost"),
    ("https://10.0.0.8", "not localhost"),
    ("https://my-pc.local", "not localhost"),
])
def test_a_real_post_needs_a_public_https_address_instagram_can_reach(monkeypatch: pytest.MonkeyPatch, base: str, problem: str) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", base)
    assert problem in instagram_publish.problems()[0]


def test_a_public_https_address_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    for base in ("https://abc.ngrok-free.app", "https://abc.ngrok-free.app/", "https://8.8.4.4:8000"):
        monkeypatch.setenv("PUBLIC_BASE_URL", base)
        assert instagram_publish.problems() == []


def test_the_status_says_the_mode_and_what_a_real_post_is_missing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert (status["post_mode"], status["dry_run"], status["live_problems"]) == ("dry_run", True, [])
    monkeypatch.setenv("POST_MODE", "live")
    status = client.get("/studio/connect/instagram", headers=ANN).json()
    assert (status["post_mode"], status["dry_run"], status["live_problems"]) == ("live", False, ["PUBLIC_BASE_URL is not set"])
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    assert client.get("/studio/connect/instagram", headers=ANN).json()["live_problems"] == []


# real posting: switched on with POST_MODE=live

def test_nothing_is_sent_to_instagram_unless_post_mode_is_live(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = Instagram()
    monkeypatch.setattr(graph.httpx, "request", pretend)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://public.example")
    monkeypatch.setenv("INSTAGRAM_DRY_RUN", "false")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "dry_run" and pretend.calls == []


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
    response = post(client, vid, written(client, vid), image=image)
    assert response.status_code == 422 and problem in response.json()["detail"]
    assert posts() == [] and pretend.calls == []


def test_a_real_post_publishes_in_three_steps_and_saves_the_post_id_and_link(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client, product="Laptops")
    shown = details(client, vid).json()
    text = shown["written"] + "\nVisit our store today."
    with caplog.at_level("DEBUG"):
        response = post(client, vid, text, image="data:image/jpeg;base64," + IMAGE)
    item = response.json()
    assert (item["status"], item["post_link"], item["post_id"], item["error"], item["caption"]) == ("posted", PERMALINK, "m1", None, text)
    # 1. the picture is on a public https address, 2. the media container is made with the address and the caption, 3. it is published
    assert pretend.paths == ["POST /ig9/media", "GET /c1", "POST /ig9/media_publish", "GET /m1"]

    create = pretend.created
    assert create["caption"] == text + shown["suffix"] and create["alt_text"] == shown["alt_text"]
    assert re.fullmatch(r"https://public\.example/public/instagram/[A-Za-z0-9_-]{43}\.jpg", create["image_url"])
    assert "location_id" not in create  # the Page has no location, so none is sent
    assert pretend.picture == JPEG  # Instagram could fetch the picture while the post was made
    assert instagram_publish.fetch(pretend.image_url.rsplit("/", 1)[1].removesuffix(".jpg")) is None  # and it is gone afterwards
    assert pretend.calls[2][2]["data"] == {"creation_id": "c1"}

    for _method, path, kwargs in pretend.calls:  # the token travels only in a header
        assert kwargs["headers"] == {"Authorization": "Bearer PAGE-TOKEN"}
        assert "TOKEN" not in path and "TOKEN" not in str(kwargs.get("data", "")) and "TOKEN" not in str(kwargs.get("params", ""))
    assert "PAGE-TOKEN" not in response.text and "PAGE-TOKEN" not in caplog.text
    [row] = posts()
    assert (row.status, row.link, row.attempts, row.payload["text"], row.payload["post_id"]) == ("posted", PERMALINK, 1, text + shown["suffix"], "m1")
    assert "PAGE-TOKEN" not in str(row.payload)
    assert f"post id m1, link {PERMALINK}" in caplog.text  # the id and the link are in the log

    ad = client.get("/studio/ads", headers=ANN).json()[0]  # and in the post log the page shows
    [logged] = version(ad)["posts"]
    assert (logged["status"], logged["link"], logged["payload"]["post_id"]) == ("posted", PERMALINK, "m1")


def test_a_real_post_is_tagged_with_the_pages_location_when_it_has_one(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    log_in(place=PLACE)
    vid = approved(client)
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "posted"
    assert pretend.created["location_id"] == "p2"


def test_a_real_post_waits_until_instagram_has_the_picture(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, states=("IN_PROGRESS", "IN_PROGRESS", "FINISHED"))
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "posted"
    assert pretend.paths.count("GET /c1") == 3 and pretend.paths.index("POST /ig9/media_publish") > pretend.paths.index("GET /c1")


def test_a_picture_instagram_cannot_use_is_a_failure_and_nothing_is_published(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, states=("ERROR",))
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and "could not use the picture" in item["error"] and item["post_link"] is None
    assert "POST /ig9/media_publish" not in pretend.paths


def test_a_refusal_from_instagram_is_shown_and_the_post_is_tried_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, fail="create")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and "The image could not be read" in item["error"] and "PAGE-TOKEN" not in item["error"]
    assert pretend.paths == ["POST /ig9/media"]  # no retry: a second try could post it twice
    assert posts()[0].attempts == 1


def test_a_failed_real_post_can_be_tried_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    go_live(monkeypatch, fail="create")
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "failed"
    go_live(monkeypatch)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert (item["status"], item["post_link"], item["error"]) == ("posted", PERMALINK, None)
    assert len(posts()) == 1


def test_a_real_post_is_made_once_and_a_second_try_is_blocked(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "posted"
    for again in (post(client, vid, written(client, vid), image=IMAGE), post(client, vid, written(client, vid))):
        assert again.status_code == 409 and "already sent" in again.json()["detail"]
    other = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"]}, headers=ANN)
    assert other.status_code == 409
    assert pretend.paths.count("POST /ig9/media_publish") == 1 and len(posts()) == 1


def test_a_post_that_went_out_without_a_link_is_not_posted_twice(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch, permalink=None)
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert (item["status"], item["post_link"], item["post_id"], item["error"]) == ("posted", None, "m1", None)
    assert pretend.paths.count("POST /ig9/media_publish") == 1
    assert post(client, vid, written(client, vid), image=IMAGE).status_code == 409


def test_a_real_post_without_a_public_address_says_so_and_sends_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    monkeypatch.delenv("PUBLIC_BASE_URL")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and item["error"] == "PUBLIC_BASE_URL is not set"
    assert pretend.calls == []


def test_a_dry_run_can_be_posted_for_real_later(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    log_in()
    vid = approved(client)
    assert post(client, vid, written(client, vid)).json()["status"] == "dry_run"
    assert post(client, vid, written(client, vid)).status_code == 409  # still a dry run: already logged
    go_live(monkeypatch)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert (item["status"], item["post_link"]) == ("posted", PERMALINK) and len(posts()) == 1
    assert post(client, vid, written(client, vid), image=IMAGE).status_code == 409  # a real post is final


def test_a_real_post_cannot_be_scheduled_and_the_other_post_button_cannot_make_one(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    vid = approved(client)
    later = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"], "schedule_at": "2999-01-01T09:00:00Z"}, headers=ANN)
    assert later.status_code == 422 and "cannot be scheduled" in later.json()["detail"]
    now = client.post(f"/studio/versions/{vid}/posts", json={"platforms": ["instagram_feed"]}, headers=ANN)
    assert version(now.json())["posts"][0]["status"] == "failed" and "needs the picture" in version(now.json())["posts"][0]["error"]
    assert pretend.calls == []


# an expired login: ask for it again and post nothing

@pytest.mark.parametrize("code", [190, 102])
def test_an_expired_login_says_to_connect_again_and_nothing_is_posted(client: TestClient, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    pretend = go_live(monkeypatch, fail="expired", code=code)
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert (item["status"], item["error"], item["post_link"], item["post_id"]) == ("failed", EXPIRED, None, None)
    assert pretend.paths == ["POST /ig9/media"]  # Instagram refused the very first step: nothing was published
    assert "Session has expired" not in str(item)

    go_live(monkeypatch)  # after the admin connects again, the same post can be made
    log_in()
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "posted"


def test_a_saved_login_that_cannot_be_read_says_to_connect_again_and_posts_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client)
    monkeypatch.setenv("CARGOFLOW_MASTER_KEY", Fernet.generate_key().decode())  # the key the login was saved with is gone
    with caplog.at_level("INFO"):
        response = post(client, vid, written(client, vid), image=IMAGE)
    assert response.status_code == 409 and response.json()["detail"] == EXPIRED
    assert posts() == [] and pretend.calls == [] and "nothing posted" not in caplog.text
    dry = post(client, vid, written(client, vid))  # the same in a dry run: the saved login is checked first
    assert dry.status_code == 409 and dry.json()["detail"] == EXPIRED


def test_the_expired_message_is_exactly_what_the_admin_is_told() -> None:
    assert graph.EXPIRED == EXPIRED == "Please connect Instagram again"


# a post that may have gone out is never sent a second time

@pytest.mark.parametrize("fail", ["lost", "server"])
def test_when_instagram_may_have_published_the_post_it_is_not_sent_again(client: TestClient, monkeypatch: pytest.MonkeyPatch, fail: str) -> None:
    pretend = go_live(monkeypatch, fail=fail)
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and "may already be on Instagram" in item["error"]
    assert pretend.paths.count("POST /ig9/media_publish") == 1
    [row] = posts()
    assert row.payload["unconfirmed"] is True

    fine = go_live(monkeypatch)  # Instagram is fine again, but the earlier post is unconfirmed: it is not posted a second time
    again = post(client, vid, written(client, vid), image=IMAGE)
    assert again.status_code == 409 and "did not confirm" in again.json()["detail"]
    assert len(posts()) == 1 and fine.calls == []


def test_a_refusal_of_the_publishing_step_is_certain_and_can_be_tried_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    go_live(monkeypatch, fail="publish")
    log_in()
    vid = approved(client)
    item = post(client, vid, written(client, vid), image=IMAGE).json()
    assert item["status"] == "failed" and "Publishing failed" in item["error"]
    go_live(monkeypatch)
    assert post(client, vid, written(client, vid), image=IMAGE).json()["status"] == "posted"


def test_two_requests_for_the_same_post_cannot_both_send_it(client: TestClient) -> None:
    log_in()
    vid = approved(client)
    with Session(app.state.get_engine()) as first, Session(app.state.get_engine()) as second:
        service_post = m.StudioPost(company_id="a", version_id=vid, platform="instagram_feed", status="scheduled", attempts=0)
        first.add(service_post)
        service._claim(first, service_post)  # the first request reserves it
        rival = m.StudioPost(company_id="a", version_id=vid, platform="instagram_feed", status="scheduled", attempts=0)
        second.add(rival)
        with pytest.raises(HTTPException) as busy:
            service._claim(second, rival)  # the second one finds it taken
    assert busy.value.status_code == 409 and "already being sent" in busy.value.detail
    assert [p.status for p in posts()] == ["posting"]


def test_a_post_that_is_under_way_cannot_be_sent_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pretend = go_live(monkeypatch)
    log_in()
    vid = approved(client)
    with Session(app.state.get_engine()) as s:
        s.add(m.StudioPost(company_id="a", version_id=vid, platform="instagram_feed", status="posting", attempts=0))
        s.commit()
    response = post(client, vid, written(client, vid), image=IMAGE)
    assert response.status_code == 409 and "already being sent" in response.json()["detail"]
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


# no secret in the repository

def test_no_token_and_no_live_switch_is_committed() -> None:
    token = re.compile(r"\bEAA[A-Za-z0-9]{30,}")  # the shape of a Facebook access token
    live = re.compile(r"^\s*POST_MODE\s*[:=]\s*[\"']?live\b", re.MULTILINE | re.IGNORECASE)
    for path in _tracked_files():
        if path.suffix.lower() in {".jpg", ".png", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file() or path == Path(__file__).resolve():
            continue
        text = path.read_text("utf-8", errors="ignore")
        assert not token.search(text), f"an access token is in {path.relative_to(ROOT)}"
        assert not live.search(text), f"live posting is switched on in {path.relative_to(ROOT)}"
    compose = (ROOT / "infra" / "docker-compose.yml").read_text("utf-8")
    assert "POST_MODE: ${POST_MODE:-dry_run}" in compose and "INSTAGRAM_DRY_RUN" not in compose
    names = {line.split("=", 1)[0] for line in (ROOT / "infra" / ".env.example").read_text("utf-8").splitlines() if "=" in line}
    assert "POST_MODE" in names
    example = {k: v for k, _, v in (line.partition("=") for line in (ROOT / "infra" / ".env.example").read_text("utf-8").splitlines())}
    assert example["POST_MODE"] == "dry_run" and example["PUBLIC_BASE_URL"] == ""
