"""Instagram Business, dry-run only: the Page check, blocking, approvals and no secrets in the repository."""
import json
import logging
import re
import socket
from pathlib import Path

import pytest

from app.social import instagram
from test_google_business import ROOT, _tracked_files

VERIFIED = {**instagram.get_account(), "account_id": "123", "status": "verified"}


def test_the_registry_has_the_pending_unverified_entry() -> None:
    assert instagram.get_account() == {
        "platform": "instagram", "username": "ad_agent_demo", "display_name": "AD_Agent", "linked_page": "AD.Agent",
        "account_id": "PENDING", "owner_email": "PENDING", "status": "not_verified"}


def test_the_registry_entry_holds_no_secret_fields() -> None:
    allowed = {"platform", "username", "display_name", "linked_page", "account_id", "owner_email", "status"}
    assert set(instagram.get_account()) == allowed


@pytest.mark.parametrize("linked", ["", "   ", None])
def test_no_linked_page_is_not_connected_even_when_the_credentials_are_set(monkeypatch: pytest.MonkeyPatch, linked) -> None:
    monkeypatch.setenv("META_APP_ID", "id-value-xyz")
    monkeypatch.setenv("META_APP_SECRET", "secret-value-xyz")
    result = instagram.connect({**instagram.get_account(), "linked_page": linked})
    assert result["connected"] is False
    assert result["message"] == "not connected: link Instagram to the Page"
    assert "xyz" not in str(result)


def test_a_page_missing_from_the_entry_is_not_connected() -> None:
    account = {k: v for k, v in instagram.get_account().items() if k != "linked_page"}
    assert instagram.connect(account)["message"] == instagram.NOT_LINKED


def test_a_linked_page_with_missing_credentials_does_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in instagram.SECRETS:
        monkeypatch.delenv(name, raising=False)
    result = instagram.connect()
    assert result["connected"] is False and result["missing"] == ["META_APP_ID", "META_APP_SECRET"]
    assert "META_APP_ID" in result["message"] and "link Instagram" not in result["message"]


def test_a_linked_page_with_credentials_is_connected_and_never_exposes_them(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("META_APP_ID", "id-value-xyz")
    monkeypatch.setenv("META_APP_SECRET", "secret-value-xyz")
    result = instagram.connect()
    assert result == {"connected": True, "missing": [], "message": "connected"}
    assert "xyz" not in str(result)


@pytest.mark.parametrize("placement", ["feed", "story"])
def test_not_verified_is_blocked(placement: str) -> None:
    assert instagram.InstagramAdapter().post(1, "approved", "Hello", placement) == "blocked"


@pytest.mark.parametrize("placement", ["feed", "story"])
def test_verified_in_dry_run_only_logs_the_payload_and_uses_no_network(caplog, monkeypatch: pytest.MonkeyPatch, placement: str) -> None:
    def no_network(*args, **kwargs):
        raise AssertionError("the adapter tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    adapter = instagram.InstagramAdapter(VERIFIED)
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        assert adapter.post(1, "approved", "Hello", placement) == "dry_run"
    logged = json.loads(caplog.text.split("nothing posted: ", 1)[1])
    assert (logged["platform"], logged["placement"], logged["text"]) == ("instagram", placement, "Hello")


def test_the_same_approved_version_cannot_be_posted_twice() -> None:
    adapter = instagram.InstagramAdapter(VERIFIED)
    adapter.post(1, "approved", "Hello")
    with pytest.raises(ValueError, match="already posted"):
        adapter.post(1, "approved", "Hello")


def test_a_version_can_go_to_the_feed_and_to_the_story_once_each() -> None:
    adapter = instagram.InstagramAdapter(VERIFIED)
    assert adapter.post(1, "approved", "Hello", "feed") == "dry_run"
    assert adapter.post(1, "approved", "Hello", "story") == "dry_run"
    with pytest.raises(ValueError, match="already posted"):
        adapter.post(1, "approved", "Hello", "story")


@pytest.mark.parametrize("status", ["draft", "pending_second", "rejected"])
def test_unapproved_drafts_are_refused(status: str) -> None:
    for account in (VERIFIED, None):
        with pytest.raises(ValueError, match="approved"):
            instagram.InstagramAdapter(account).post(1, status, "Hello")


def test_an_unknown_placement_is_refused() -> None:
    with pytest.raises(ValueError, match="placement"):
        instagram.InstagramAdapter(VERIFIED).post(1, "approved", "Hello", "reel")


def test_no_secrets_in_tracked_files() -> None:
    """Instagram adds no secret of its own. Every Meta and Instagram credential in a tracked file is empty or a placeholder."""
    assignment = re.compile(r"(?:META_APP_ID|META_APP_SECRET|INSTAGRAM_TOKEN)[ \t]*=[ \t]*(\S*)")
    for path in _tracked_files():
        if path.suffix.lower() in {".jpg", ".png", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file() or path == Path(__file__).resolve():
            continue
        for value in assignment.findall(path.read_text("utf-8", errors="ignore")):
            assert value in {"", "your-app-id", "your-app-secret", "your-token"} or value.startswith("${"), (
                f"a value is set for a Meta or Instagram credential in {path.relative_to(ROOT)}")
    example = (ROOT / "infra" / ".env.example").read_text("utf-8")
    names = {line.split("=", 1)[0] for line in example.splitlines() if "=" in line}  # not written as NAME=, so no scan trips on it
    assert {"META_APP_ID", "META_APP_SECRET"} <= names
