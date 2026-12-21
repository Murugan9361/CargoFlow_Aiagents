"""Call scripts: a draft you edit and a published copy you can roll back.

A script is refused if it holds a price, and the opening must say the caller is an AI. A test never places a call.
"""

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import AgentKit, KitError
from cargoflow_shared.agent_kit.guards import contains_price
from cargoflow_shared.profile import active_profile

from app.models import CallScriptRow
from app.service import now

DEFAULTS: list[tuple[str, str, str]] = [
    ("opening", "Opening and AI disclosure",
     "Hello, I am the AI assistant of {company}. You asked for a call about {topic}. May I ask three quick questions?"),
    ("qualifying", "Qualifying questions",
     "Could you tell me a little about your business? What problem are you hoping to solve? "
     "When would you like to get started? Is there a budget set aside? A yes or no is enough, no figures needed."),
    ("book_demo", "Book a demo",
     "I can book a short demo with one of our team. Which day and time suit you? I will confirm the slot by message."),
    ("busy", "Busy or wrong time",
     "No problem, I can call back at a better time. When would suit you?"),
]  # fmt: skip
AI_WORD = re.compile(r"\bAI\b")


def _view(r: CallScriptRow) -> dict[str, Any]:
    changed = r.published_body is None or r.body != r.published_body
    return {
        "key": r.key, "name": r.name, "body": r.body, "version": r.version,
        "status": "draft" if changed else "published",
        "published_version": r.published_version, "can_roll_back": len(r.history or []) >= 2,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }  # fmt: skip


def _row(s: Session, key: str) -> CallScriptRow:
    row = s.scalar(select(CallScriptRow).where(CallScriptRow.key == key))
    if row is None:
        raise KitError(404, "No such script")
    return row


async def list_scripts(kit: AgentKit) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        have = {r.key for r in s.scalars(select(CallScriptRow))}
        for key, name, body in DEFAULTS:  # the starter set is a draft until a person publishes it
            if key not in have:
                s.add(CallScriptRow(key=key, name=name, body=body, version=1, history=[]))
        s.flush()
        order = {k: i for i, (k, _, _) in enumerate(DEFAULTS)}
        rows = sorted(s.scalars(select(CallScriptRow)), key=lambda r: order.get(r.key, 99))
        return {"languages": active_profile().company.languages, "scripts": [_view(r) for r in rows]}

    return await kit.db(go)


def _check(key: str, body: str) -> str:
    body = body.strip()
    if not body:
        raise KitError(422, "A script cannot be empty")
    if contains_price(body):
        raise KitError(422, "A script cannot hold a price: leave price talk to a salesperson")
    if key == "opening" and not AI_WORD.search(body):
        raise KitError(422, "The opening must say that the caller is an AI")
    return body


async def save(kit: AgentKit, key: str, body: str) -> dict[str, Any]:
    body = _check(key, body)

    def go(s: Session) -> dict[str, Any]:
        r = _row(s, key)
        if body != r.body:
            r.body, r.version, r.updated_at = body, r.version + 1, now()
            kit.audit(s, "calling-agent", "script.save", key=key, version=r.version)
        return _view(r)

    return await kit.db(go)


async def publish(kit: AgentKit, key: str) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        r = _row(s, key)
        if r.published_body is not None and r.body == r.published_body:
            raise KitError(409, "Nothing to publish: the draft is already the published script")
        r.published_body, r.published_version = r.body, r.version
        r.history = [*(r.history or []), {"version": r.version, "body": r.body, "at": now().isoformat()}]
        kit.audit(s, "calling-agent", "script.publish", key=key, version=r.version)
        return _view(r)

    return await kit.db(go)


async def roll_back(kit: AgentKit, key: str) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        r = _row(s, key)
        hist = list(r.history or [])
        if len(hist) < 2:
            raise KitError(409, "There is no earlier published version to go back to")
        hist.pop()
        prev = hist[-1]
        r.history, r.published_body, r.published_version = hist, prev["body"], prev["version"]
        r.body, r.version, r.updated_at = prev["body"], prev["version"], now()
        kit.audit(s, "calling-agent", "script.rollback", key=key, to=prev["version"])
        return _view(r)

    return await kit.db(go)


async def test_script(kit: AgentKit, key: str) -> dict[str, Any]:
    """Shows the script as the lead would hear it. No call is placed."""

    def go(s: Session) -> dict[str, Any]:
        r = _row(s, key)
        company = active_profile().company.name
        text = r.body.replace("{company}", company).replace("{topic}", "your request")
        kit.audit(s, "calling-agent", "script.test", key=key)
        return {"text": text, "note": "Test only: no call was placed and no lead was contacted."}

    return await kit.db(go)
