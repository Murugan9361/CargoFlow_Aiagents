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
            fields = dict((company.extra or {}).get("fields") or {})
            changed = False
            for key, wanted in (("email", email), ("phone", phone)):
                value = (fields.get(key) or {}).get("value")
                found = normalize_phone(value) if key == "phone" else (value or "").lower()
                if wanted and value and found == wanted:
                    hashes |= _hashes(value if key == "email" else None, value if key == "phone" else None)
                    fields[key] = {"status": "not_found", "value": None, "source_url": None}
                    changed = True
            if changed:
                company.extra = {**company.extra, "fields": fields}  # reassigned so the JSON change is saved
                deleted += 1
        session.commit()
    await redis.sadd(suppression_key(prefix), *hashes)
    return deleted
