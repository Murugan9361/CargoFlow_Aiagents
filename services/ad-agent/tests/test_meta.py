"""Meta (Facebook Page and Instagram), dry-run only: connect, blocking, approvals and no secrets in the repository."""
import logging
import re
import socket
from pathlib import Path

import pytest

from app.social import meta
from test_google_business import ROOT, _tracked_files

VERIFIED = {"platform": meta.PLATFORM, "account_id": "123", "status": "verified", "owner_email": "owner@example.com"}


def test_the_registry_has_the_pending_unverified_entry() -> None:
    account = meta.get_account()
    assert (account["platform"], account["account_id"], account["status"], account["owner_email"]) == (
        "meta", "PENDING", "not_verified", "PENDING")


def test_missing_secrets_do_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in meta.SECRETS:
        monkeypatch.delenv(name, raising=False)
    assert meta.connect() == {"connected": False, "missing": list(meta.SECRETS)}


def test_connect_never_exposes_the_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("META_APP_ID", "id-value-xyz")
    monkeypatch.setenv("META_APP_SECRET", "secret-value-xyz")
    result = meta.connect()
    assert result == {"connected": True, "missing": []}
    assert "xyz" not in str(result)


def test_not_verified_is_blocked() -> None:
    assert meta.MetaAdapter().post(1, "approved", "Hello") == "blocked"


def test_verified_in_dry_run_only_logs_and_uses_no_network(caplog, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args, **kwargs):
        raise AssertionError("the adapter tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    adapter = meta.MetaAdapter(VERIFIED)
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        assert adapter.post(1, "approved", "Hello") == "dry_run"
    assert "dry run, nothing posted" in caplog.text and "Hello" in caplog.text


def test_the_same_version_cannot_be_posted_twice() -> None:
    adapter = meta.MetaAdapter(VERIFIED)
    adapter.post(1, "approved", "Hello")
    with pytest.raises(ValueError, match="already posted"):
        adapter.post(1, "approved", "Hello")


@pytest.mark.parametrize("status", ["draft", "pending_second", "rejected"])
def test_unapproved_drafts_are_refused(status: str) -> None:
    for account in (VERIFIED, None):
        with pytest.raises(ValueError, match="approved"):
            meta.MetaAdapter(account).post(1, status, "Hello")


def test_no_secrets_in_tracked_files() -> None:
    assignment = re.compile(r"META_APP_(?:ID|SECRET)[ \t]*=[ \t]*(\S*)")
    for path in _tracked_files():
        if path.suffix.lower() in {".jpg", ".png", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file() or path == Path(__file__).resolve():
            continue
        for value in assignment.findall(path.read_text("utf-8", errors="ignore")):
            assert value in {"", "your-app-id", "your-app-secret"} or value.startswith("${"), (
                f"a value is set for a Meta credential in {path.relative_to(ROOT)}")
    example = (ROOT / "infra" / ".env.example").read_text("utf-8")
    names = {line.split("=", 1)[0] for line in example.splitlines() if "=" in line}  # not written as NAME=, so no scan trips on it
    assert {"META_APP_ID", "META_APP_SECRET"} <= names
