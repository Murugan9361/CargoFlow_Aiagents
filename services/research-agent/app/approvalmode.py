"""Where an approval happens: in the Research Agent (the default) or in the Outreach Agent.

"research": a person approves the Verified rows here and exactly those are sent to Outreach as approved leads.
"outreach": the person only chooses which Verified rows to send; they arrive in Outreach as submissions
(`pending_approval`) and are approved there. Either way nothing is emailed without Outreach's own batch approval.

Set on the page, kept in Redis and loaded when the service starts, like the blocked countries (app/compliance.py).
"""

from typing import Any

KEY = "research-agent:approval_where"
WHERE = ("research", "outreach")
_where = "research"


def where() -> str:
    return _where


def reset() -> None:
    global _where
    _where = "research"


def clean(value: str) -> str:
    text = (value or "").strip().lower()
    if text not in WHERE:
        raise ValueError(f"approval_where must be one of: {', '.join(WHERE)}")
    return text


async def load(redis: Any, prefix: str) -> None:
    global _where
    raw = await redis.get(f"{prefix}:{KEY}")
    if raw:
        value = raw.decode() if isinstance(raw, bytes) else str(raw)
        _where = value if value in WHERE else "research"


async def save(redis: Any, prefix: str, value: str) -> str:
    global _where
    _where = clean(value)
    await redis.set(f"{prefix}:{KEY}", _where)
    return _where
