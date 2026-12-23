"""Google Business Profile, dry-run only: connect, blocking, approvals and no secrets in the repository."""
import logging
import re
import subprocess
from pathlib import Path

import pytest

from app.social import google_business as gb

ROOT = Path(__file__).resolve().parents[3]
VERIFIED = {"platform": gb.PLATFORM, "account_id": "123", "status": "verified", "owner_email": "owner@example.com"}


def test_the_registry_has_the_pending_unverified_entry() -> None:
    account = gb.get_account()
    assert (account["account_id"], account["status"], account["owner_email"]) == ("PENDING", "not_verified", "PENDING")


def test_missing_secrets_do_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in gb.SECRETS:
        monkeypatch.delenv(name, raising=False)
    assert gb.connect() == {"connected": False, "missing": list(gb.SECRETS)}


def test_connect_never_exposes_the_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_ID", "id-value-xyz")
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_SECRET", "secret-value-xyz")
    result = gb.connect()
    assert result == {"connected": True, "missing": []}
    assert "xyz" not in str(result)


def test_the_accounts_list_shows_status_and_whether_credentials_are_added(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in gb.SECRETS:
        monkeypatch.delenv(name, raising=False)
    [account] = gb.accounts()
    assert (account["label"], account["status"], account["credentials_set"]) == ("Google Business Profile", "not_verified", False)
    assert account["missing"] == list(gb.SECRETS)
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_ID", "id-value-xyz")
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_SECRET", "secret-value-xyz")
    [account] = gb.accounts()
    assert account["credentials_set"] is True and account["missing"] == []
    assert "xyz" not in str(account)


def test_not_verified_is_blocked() -> None:
    adapter = gb.GoogleBusinessAdapter()
    assert adapter.post(1, "approved", "Hello") == "blocked"


def test_unverified_can_be_allowed_as_a_dry_run_that_only_logs(caplog) -> None:
    adapter = gb.GoogleBusinessAdapter()
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        assert adapter.post(1, "approved", "Hello", allow_unverified_dry_run=True) == "dry_run"
    assert "nothing posted" in caplog.text and "not_verified" in caplog.text


def test_allowing_unverified_does_not_let_an_unapproved_draft_through() -> None:
    with pytest.raises(ValueError, match="approved"):
        gb.GoogleBusinessAdapter().post(1, "draft", "Hello", allow_unverified_dry_run=True)


def test_verified_in_dry_run_only_logs(caplog) -> None:
    adapter = gb.GoogleBusinessAdapter(VERIFIED)
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        assert adapter.post(1, "approved", "Hello") == "dry_run"
    assert "dry run, nothing posted" in caplog.text and "Hello" in caplog.text


def test_the_same_version_cannot_be_posted_twice() -> None:
    adapter = gb.GoogleBusinessAdapter(VERIFIED)
    adapter.post(1, "approved", "Hello")
    with pytest.raises(ValueError, match="already posted"):
        adapter.post(1, "approved", "Hello")


@pytest.mark.parametrize("status", ["draft", "pending_second", "rejected"])
def test_unapproved_drafts_are_refused(status: str) -> None:
    for account in (VERIFIED, None):
        with pytest.raises(ValueError, match="approved"):
            gb.GoogleBusinessAdapter(account).post(1, status, "Hello")


def _tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "-c", "safe.directory=*", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        return [ROOT / name for name in out.decode().split("\0") if name]
    except (OSError, subprocess.CalledProcessError):
        skip = {".git", "node_modules", ".venv", "__pycache__"}
        return [p for p in ROOT.rglob("*") if p.is_file() and not skip & set(p.parts) and p.name != ".env"]


def test_no_secrets_in_tracked_files() -> None:
    assignment = re.compile(r"GOOGLE_BUSINESS_CLIENT_(?:ID|SECRET)[ \t]*=[ \t]*(\S*)")
    google_secret = re.compile(r"GOCSPX-[A-Za-z0-9_-]{10,}")
    for path in _tracked_files():
        if path.suffix.lower() in {".jpg", ".png", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file() or path == Path(__file__).resolve():
            continue
        text = path.read_text("utf-8", errors="ignore")
        assert not google_secret.search(text), f"a Google client secret is in {path.relative_to(ROOT)}"
        for value in assignment.findall(text):
            assert value in {"", "your-client-id", "your-client-secret"} or value.startswith("${"), (
                f"a value is set for a Google credential in {path.relative_to(ROOT)}")
    example = (ROOT / "infra" / ".env.example").read_text("utf-8")
    assert "GOOGLE_BUSINESS_CLIENT_ID=" in example and "GOOGLE_BUSINESS_CLIENT_SECRET=" in example
