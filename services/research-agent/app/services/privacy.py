"""Delete-my-data: removes this service's copy of a person and keeps them from being re-added."""
import hashlib
import logging
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app import models as m
from app.adapters import Contact
from app.services.dedupe import normalize_phone

log = logging.getLogger(__name__)


def suppression_key(prefix: str) -> str:
    return f"{prefix}:research-agent:suppressed"


def _hashes(email: str | None, phone: str | None) -> set[str]:
    values = []
    if email:
        values.append("email:" + email.strip().lower())
    if digits := normalize_phone(phone):
        values.append("phone:" + digits)
    return {hashlib.sha256(v.encode()).hexdigest() for v in values}


async def without_suppressed(redis: Redis, prefix: str, contacts: list[Contact]) -> list[Contact]:
    kept = []
    for contact in contacts:
        hashes = _hashes(contact.email, contact.phone)
        if hashes and any(await redis.smismember(suppression_key(prefix), list(hashes))):
            continue
        kept.append(contact)
    return kept


_GONE = {"status": "not_found", "value": None, "source_url": None, "note": "Not found on a public source"}


def _same(value: Any, email: str | None, phone: str | None) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return bool(email and value.strip().lower() == email) or bool(phone and normalize_phone(value) == phone)


def _mentions(text: Any, email: str | None, phone: str | None) -> bool:
    """A snippet or note that quotes the person's email or phone."""
    if not isinstance(text, str) or not text:
        return False
    return bool(email and email in text.lower()) or bool(phone and phone in "".join(ch for ch in text if ch.isdigit()))


def scrub(extra: dict[str, Any], email: str | None, phone: str | None) -> tuple[dict[str, Any], set[str]]:
    """The stored copy of one organisation without this person's email or phone: not in the fields, not in the list of
    contacts found, and not in any snippet that quotes them. Returns the copy and the hashes of what was removed."""
    removed: set[str] = set()
    out = dict(extra)
    fields = {k: dict(v) if isinstance(v, dict) else v for k, v in (extra.get("fields") or {}).items()}
    for key, wanted in (("email", email), ("phone", phone)):
        cell = fields.get(key)
        if isinstance(cell, dict) and _same(cell.get("value"), email if key == "email" else None, phone if key == "phone" else None):
            removed |= _hashes(cell["value"] if key == "email" else None, cell["value"] if key == "phone" else None)
            fields[key] = dict(_GONE)
    for key, cell in fields.items():
        if isinstance(cell, dict) and any(_mentions(cell.get(k), email, phone) for k in ("snippet", "quote")):
            removed |= _hashes(email, phone)
            fields[key] = {**cell, "snippet": None, "quote": None}
    if fields:
        out["fields"] = fields
    contacts = extra.get("contacts")
    if isinstance(contacts, dict):
        kept: dict[str, Any] = {}
        for kind, items in contacts.items():
            if not isinstance(items, list):
                kept[kind] = items
                continue
            keep = []
            for item in items:
                value = item.get("value") if isinstance(item, dict) else item
                if _same(value, email, phone):
                    removed |= _hashes(value if kind == "emails" else None, value if kind == "phones" else None)
                    continue
                if isinstance(item, dict) and any(_mentions(item.get(k), email, phone) for k in ("snippet", "quote")):
                    removed |= _hashes(email, phone)
                    item = {**item, "snippet": None, "quote": None}
                keep.append(item)
            kept[kind] = keep
        out["contacts"] = kept
    return (out, removed) if removed else (extra, set())


async def delete_person(engine: Engine, redis: Redis, prefix: str, payload: dict[str, Any]) -> int:
    email = (payload.get("email") or "").strip().lower() or None
    phone = normalize_phone(payload.get("phone"))
    if not email and not phone:
        log.warning("deletion request has neither email nor phone; nothing to match on")
        return 0

    deleted = 0
    hashes = _hashes(email, phone)
    with Session(engine) as session:
        for person in session.scalars(select(m.DecisionMaker)):
            same_email = email is not None and (person.email or "").strip().lower() == email
            same_phone = phone is not None and normalize_phone(person.phone) == phone
            if same_email or same_phone:
                hashes |= _hashes(person.email, person.phone)
                session.delete(person)
                deleted += 1
        if phone:
            matching = [
                c.id for c in session.scalars(select(m.CompanyFound).where(m.CompanyFound.phone.is_not(None)))
                if normalize_phone(c.phone) == phone
            ]
            if matching:
                session.execute(update(m.CompanyFound).where(m.CompanyFound.id.in_(matching)).values(phone=None))
                deleted += len(matching)
        for company in session.scalars(select(m.CompanyFound).where(m.CompanyFound.source == "web")):
            extra, found_hashes = scrub(company.extra or {}, email, phone)
            if found_hashes:
                hashes |= found_hashes
                company.extra = extra  # reassigned so the JSON change is saved
                deleted += 1
        session.commit()
    await redis.sadd(suppression_key(prefix), *hashes)
    return deleted
