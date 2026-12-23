"""The accounts listed on the Accounts screen. A credential is only reported as added or missing, never returned."""
import json
from pathlib import Path
from typing import Any

from app.social import google_business, instagram, meta

REGISTRY = Path(__file__).with_name("registry.json")


def _note(missing: list[str], provider: str, status: str) -> str | None:
    if missing:
        return f"To finish connecting, add {' and '.join(missing)} to infra/.env, then verify the account with {provider}."
    if status != "verified":
        return f"Credentials are added. The account still needs to be verified with {provider}."
    return None


def _view(entry: dict[str, Any]) -> dict[str, Any] | None:
    platform, details = entry["platform"], {}
    if platform == google_business.PLATFORM:
        label, name, provider, found = "Google Business Profile", entry["name"], "Google", google_business.connect()
    elif platform == meta.PLATFORM:
        label, name, provider, found = "Meta (Facebook Page)", entry["name"], "Meta", meta.connect()
    elif platform == instagram.PLATFORM:
        label, name, provider, found = "Instagram", entry["display_name"], "Meta", instagram.connect(entry)
        details = {"Username": entry["username"], "Linked Facebook Page": entry.get("linked_page") or "Not linked"}
    else:
        return None
    note = _note(found["missing"], provider, entry["status"])
    if platform == instagram.PLATFORM and not str(entry.get("linked_page") or "").strip():
        note = instagram.NOT_LINKED[0].upper() + instagram.NOT_LINKED[1:] + "."
    return {
        "platform": platform, "label": label, "name": name, "account_id": entry["account_id"],
        "owner_email": entry["owner_email"], "status": entry["status"], "connected": found["connected"],
        "credentials_set": not found["missing"], "missing": found["missing"], "details": details, "note": note,
    }


def accounts() -> list[dict[str, Any]]:
    """Every registered account, in registry order."""
    return [view for entry in json.loads(REGISTRY.read_text("utf-8"))["accounts"] if (view := _view(entry))]
