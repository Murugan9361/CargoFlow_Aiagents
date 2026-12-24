"""The contacts of a run as they were found: a table in the chat and a CSV, both written by code from stored evidence.

Only Verified rows are listed: an official website confirmed by the code and an email or phone read from it. Every value is
the stored value, with the page it was read from and when. Nothing is invented, completed or reformatted; the one change is
in the CSV, where a cell that a spreadsheet would run as a formula is made harmless (see `_safe`).
"""

import csv
import io
import re
from typing import Any

from sqlalchemy.orm import Session

from app import models as m
from app.services import gate

COLUMNS = (
    "organisation", "status", "email", "email_source_url", "email_evidence", "email_fetched_at",
    "phone", "phone_source_url", "phone_evidence", "phone_fetched_at", "website", "address", "checked_by", "run_id", "batch",
)
_PHONE_LIKE = re.compile(r"^[+\-]?[\d\s().\-/]+$")


def _field(extra: dict[str, Any], key: str) -> dict[str, Any]:
    cell = ((extra or {}).get("fields") or {}).get(key)
    return cell if isinstance(cell, dict) else {}


def status_of(row: dict[str, Any]) -> str:
    if row["handoff"] == "sent":
        return "Sent to Outreach"
    if row["handoff"] == "pending_delivery":
        return "Queued for Outreach"
    return "Verified"


def rows_of(session: Session, run_id: int) -> list[dict[str, Any]]:
    """The Verified rows of a run, each with its contacts and where they were read."""
    out = []
    for row in gate.numbered(session, run_id):
        if not row["approvable"] or not (row["email"] or row["phone"]):
            continue
        company = session.get(m.CompanyFound, row["id"])
        extra = (company.extra if company else None) or {}
        email, phone = _field(extra, "email"), _field(extra, "phone")
        out.append({
            "number": row["number"], "id": row["id"], "name": row["name"], "batch": row["batch"], "status": status_of(row),
            "email": row["email"], "email_source": email.get("source_url") if row["email"] else None,
            "email_evidence": email.get("snippet") if row["email"] else None,
            "email_fetched_at": email.get("fetched_at") if row["email"] else None,
            "phone": row["phone"], "phone_source": phone.get("source_url") if row["phone"] else None,
            "phone_evidence": phone.get("snippet") if row["phone"] else None,
            "phone_fetched_at": phone.get("fetched_at") if row["phone"] else None,
            "website": _field(extra, "website").get("value"), "address": _field(extra, "address").get("value"),
            "checked_by": extra.get("checked_by"),
        })
    return out


def _safe(value: Any) -> str:
    """A cell as stored. A spreadsheet would run text that starts with = @ or a tab as a formula, and + or - unless it is only
    a number, so those cells get a leading apostrophe: the one place a stored value is touched."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "@", "\t", "\r") or (text[:1] in ("+", "-") and not _PHONE_LIKE.match(text)):
        return "'" + text
    return text


def csv_text(rows: list[dict[str, Any]], run_id: int) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for r in rows:
        writer.writerow([_safe(v) for v in (
            r["name"], r["status"], r["email"], r["email_source"], r["email_evidence"], r["email_fetched_at"],
            r["phone"], r["phone_source"], r["phone_evidence"], r["phone_fetched_at"], r["website"], r["address"],
            r["checked_by"], run_id, r["batch"])])
    return buffer.getvalue()


def table(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the chat shows for each row: the stored values and the links to the pages they were read from."""
    keys = ("number", "name", "status", "email", "email_source", "phone", "phone_source", "website")
    return [{k: r[k] for k in keys} for r in rows]
