"""A short note for each lead about the rules of its country, and the countries whose leads are never sent.

The notes are reminders, not legal advice: they name the law a sender should check. The country of a lead comes from
its own website (its declared address, else its web address) or, failing that, from the country that was searched,
and the row says which. Blocking is the one country setting this service has: it never limits where a search may
run, only whether a lead may be passed to the Outreach Agent.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import geo

BLOCKED_KEY = "research-agent:blocked_countries"
_runtime: set[str] = set()  # set on the page, kept in Redis and loaded when the service starts
_from_env: set[str] = set()


@lru_cache
def _data() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("compliance.json").read_text(encoding="utf-8"))


def guidance() -> str:
    return _data()["guidance"]


def note(country: str | None) -> str:
    """The reminder for one country code, always ending with the statement that it is guidance only."""
    data = _data()
    code = (country or "").upper()
    if not code or geo.country_name(code) is None:
        text = data["notes"]["unknown"]
    else:
        group = next((g for g, members in data["groups"].items() if code in members), None)
        text = data["notes"].get(code) or (data["notes"].get(group) if group else None) or data["notes"]["default"]
    return f"{text} {data['guidance']}"


def configure(from_env: tuple[str, ...] | list[str] = (), runtime: list[str] | None = None) -> None:
    global _from_env, _runtime
    _from_env = {c.upper() for c in from_env}
    if runtime is not None:
        _runtime = {c.upper() for c in runtime}


def clean(codes: list[str]) -> list[str]:
    """Country codes as stored: two capital letters, real countries only."""
    out = []
    for raw in codes:
        code = geo.country_code(str(raw)) or str(raw).strip().upper()
        if geo.country_name(code) is None:
            raise ValueError(f"{str(raw)[:20]!r} is not a country")
        out.append(code)
    return sorted(dict.fromkeys(out))


def blocked_countries() -> list[str]:
    return sorted(_from_env | _runtime)


def fixed_countries() -> list[str]:
    """Blocked by the service's own settings: the page shows them and cannot unblock them."""
    return sorted(_from_env)


def is_blocked(country: str | None) -> bool:
    return bool(country) and country.upper() in (_from_env | _runtime)


def blocked_reason(country: str | None) -> str | None:
    if not is_blocked(country):
        return None
    return f"Leads from {geo.country_name(country.upper())} are blocked from being sent to the Outreach Agent (Settings)."


async def load(redis: Any, prefix: str) -> None:
    raw = await redis.get(f"{prefix}:{BLOCKED_KEY}")
    if raw:
        configure(tuple(_from_env), json.loads(raw))


async def save(redis: Any, prefix: str, codes: list[str]) -> list[str]:
    cleaned = clean(codes)
    await redis.set(f"{prefix}:{BLOCKED_KEY}", json.dumps(cleaned))
    configure(tuple(_from_env), cleaned)
    return blocked_countries()
