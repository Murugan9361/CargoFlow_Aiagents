"""The Accounts screen's list: three accounts, what is missing, and never a secret value."""
import json

import pytest

from app.social import accounts as social_accounts

ALL_SECRETS = ("GOOGLE_BUSINESS_CLIENT_ID", "GOOGLE_BUSINESS_CLIENT_SECRET", "META_APP_ID", "META_APP_SECRET")


def by_platform() -> dict[str, dict]:
    return {a["platform"]: a for a in social_accounts.accounts()}


@pytest.fixture
def no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ALL_SECRETS:
        monkeypatch.delenv(name, raising=False)


def test_lists_google_meta_and_instagram_in_order(no_secrets) -> None:
    listed = social_accounts.accounts()
    assert [(a["platform"], a["label"]) for a in listed] == [
        ("google_business_profile", "Google Business Profile"), ("meta", "Meta (Facebook Page)"), ("instagram", "Instagram")]


def test_nothing_is_connected_without_credentials(no_secrets) -> None:
    for account in social_accounts.accounts():
        assert (account["connected"], account["credentials_set"], account["status"]) == (False, False, "not_verified")
    assert by_platform()["google_business_profile"]["missing"] == ["GOOGLE_BUSINESS_CLIENT_ID", "GOOGLE_BUSINESS_CLIENT_SECRET"]
    assert by_platform()["meta"]["missing"] == ["META_APP_ID", "META_APP_SECRET"]
    assert "add META_APP_ID and META_APP_SECRET to infra/.env" in by_platform()["instagram"]["note"]


def test_instagram_shows_its_username_display_name_and_linked_page(no_secrets) -> None:
    instagram = by_platform()["instagram"]
    assert instagram["name"] == "AD_Agent"
    assert instagram["details"] == {"Username": "ad_agent_demo", "Linked Facebook Page": "AD.Agent"}


def test_credentials_added_means_connected_but_still_not_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ALL_SECRETS:
        monkeypatch.setenv(name, "value-xyz")
    for account in social_accounts.accounts():
        assert (account["connected"], account["credentials_set"], account["missing"]) == (True, True, [])
        assert "still needs to be verified" in account["note"]
    assert "xyz" not in json.dumps(social_accounts.accounts())  # no secret value ever leaves


def test_an_instagram_without_a_linked_page_says_to_link_it(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ALL_SECRETS:
        monkeypatch.setenv(name, "value-xyz")
    entry = {"platform": "instagram", "username": "u", "display_name": "D", "linked_page": "", "account_id": "PENDING",
             "owner_email": "PENDING", "status": "not_verified"}
    view = social_accounts._view(entry)
    assert view["connected"] is False
    assert view["note"] == "Not connected: link Instagram to the Page."
    assert view["details"]["Linked Facebook Page"] == "Not linked"


def test_a_verified_connected_account_has_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ALL_SECRETS:
        monkeypatch.setenv(name, "value-xyz")
    entry = {"platform": "meta", "name": "Meta", "account_id": "1", "owner_email": "o@example.com", "status": "verified"}
    view = social_accounts._view(entry)
    assert (view["connected"], view["note"]) == (True, None)


def test_a_login_from_the_connect_page_makes_instagram_connected(no_secrets) -> None:
    login = {"account_id": "ig9", "username": "ad_agent_demo"}
    instagram = {a["platform"]: a for a in social_accounts.accounts({"instagram": login})}["instagram"]
    assert (instagram["connected"], instagram["account_id"]) == (True, "ig9")
    assert instagram["details"]["Logged in as"] == "@ad_agent_demo"
    assert instagram["note"] == "Logged in. The account still needs to be verified with Meta."
    assert by_platform()["meta"]["connected"] is False  # only Instagram is affected
