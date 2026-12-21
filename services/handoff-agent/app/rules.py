"""The handoff rules as plain functions. No database, no clock of their own: the caller passes `now`.

Every time here is an aware datetime. Times are stored in UTC and worked out in India time (IST).
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cargoflow_shared.agent_kit.guards import strip_prices

CONFIG_PATH = Path(__file__).with_name("handoff.json")
NOT_GIVEN = "not provided"


@lru_cache
def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _clock(text: str) -> time:
    hour, minute = text.split(":")
    return time(int(hour), int(minute))


def tz(cfg: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(cfg["timezone"])


def aware(now: datetime | None) -> datetime:
    now = now or datetime.now(UTC)
    return now if now.tzinfo else now.replace(tzinfo=UTC)


# ---- H1: which team ------------------------------------------------------------------------------------


def team_for(city: str | None, state: str | None, cfg: dict[str, Any] | None = None) -> str:
    """'chennai' for Chennai and anywhere in Tamil Nadu, otherwise 'national' (shared by round-robin)."""
    cfg = cfg or load_config()
    if (state or "").strip().lower() in cfg["tamil_nadu_states"]:
        return "chennai"
    if (city or "").strip().lower() in cfg["tamil_nadu_cities"]:
        return "chennai"
    return "national"


def pick_owner(team: dict[str, Any], taken_before: int) -> str | None:
    """Round-robin over the team's members. `taken_before` = how many leads the team already got.

    With no members listed the owner is None: the lead waits in the team queue, no name is invented.
    """
    members = team.get("members") or []
    return members[taken_before % len(members)] if members else None


# ---- H4: working time and deadlines -------------------------------------------------------------------


def _is_working_day(local: datetime, cfg: dict[str, Any]) -> bool:
    return local.weekday() in cfg["working_days"]


def in_working_time(now: datetime, cfg: dict[str, Any] | None = None) -> bool:
    cfg = cfg or load_config()
    local = aware(now).astimezone(tz(cfg))
    return _is_working_day(local, cfg) and _clock(cfg["work_start"]) <= local.time() < _clock(cfg["work_end"])


def next_working_day_at(now: datetime, at: str, cfg: dict[str, Any] | None = None) -> datetime:
    """The next working day (never today) at the given clock time, e.g. '10:30'."""
    cfg = cfg or load_config()
    local = aware(now).astimezone(tz(cfg))
    day = local.date() + timedelta(days=1)
    while day.weekday() not in cfg["working_days"]:
        day += timedelta(days=1)
    return datetime.combine(day, _clock(at), tzinfo=tz(cfg)).astimezone(UTC)


@dataclass(frozen=True)
class Timing:
    deadline_at: datetime  # when the salesperson must have called
    deadline_text: str  # what the lead is told
    clock_starts_at: datetime  # when the pickup clock starts running
    escalate_at: datetime  # no pickup by now: tell the sales head


def timing_for(now: datetime, cfg: dict[str, Any] | None = None) -> Timing:
    """In working time: 15 minutes. Otherwise: by 10:30 the next working day (the clock starts at 10:00)."""
    cfg = cfg or load_config()
    now = aware(now)
    quick = now + timedelta(minutes=cfg["response_minutes"])
    if in_working_time(now, cfg) and in_working_time(quick - timedelta(seconds=1), cfg):
        start, deadline = now, quick
        text = f"within {cfg['response_minutes']} minutes"
    else:
        start = next_working_day_at(now, cfg["work_start"], cfg)
        deadline = next_working_day_at(now, cfg["next_day_deadline"], cfg)
        text = f"by {cfg['next_day_deadline']} the next working day"
    return Timing(deadline, text, start, start + timedelta(minutes=cfg["escalate_after_minutes"]))


def demo_slot(deadline: datetime, cfg: dict[str, Any] | None = None) -> tuple[datetime, datetime]:
    """A held slot one hour after the deadline, on the half hour, inside working time. A mock hold."""
    cfg = cfg or load_config()
    zone = tz(cfg)
    start = aware(deadline) + timedelta(hours=1)
    local = start.astimezone(zone)
    local = local.replace(minute=30 if local.minute > 0 else 0, second=0, microsecond=0)
    if local.minute == 30 and start.astimezone(zone).minute > 30:
        local = (local + timedelta(hours=1)).replace(minute=0)
    length = timedelta(minutes=cfg["demo_minutes"])
    end_ok = datetime.combine(local.date(), _clock(cfg["work_end"]), tzinfo=zone)
    if not (_is_working_day(local, cfg) and _clock(cfg["work_start"]) <= local.time() and local + length <= end_ok):
        local = next_working_day_at(local, "11:00", cfg).astimezone(zone)
    return local.astimezone(UTC), (local + length).astimezone(UTC)


# ---- H2: the brief -------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    return strip_prices(str(value).strip()) if value not in (None, "", [], {}) else NOT_GIVEN


def build_brief(data: dict[str, Any]) -> dict[str, Any]:
    """One page for the salesperson. Anything not given says 'not provided': nothing is guessed."""
    contact = data.get("contact") or {}
    pains = [strip_prices(str(p).strip()) for p in (data.get("pains") or []) if str(p).strip()]
    reasons = [strip_prices(str(r).strip()) for r in (data.get("score_reasons") or []) if str(r).strip()]
    return {
        "company": _text(data.get("company")),
        "contact": {
            "name": _text(contact.get("name")),
            "role": _text(contact.get("role")),
            "phone": _text(contact.get("phone")),
            "email": _text(contact.get("email")),
        },
        "location": _text(", ".join(x for x in (data.get("city"), data.get("state")) if x)),
        "score": data.get("score"),
        "score_reasons": reasons or [NOT_GIVEN],
        "pains_in_their_words": pains or [NOT_GIVEN],
        "recording_link": _text(data.get("recording_link")),
        "next_step": _text(data.get("next_step")),
        "language": _text(data.get("language")),
        "pricing": "Not discussed by the agent. The salesperson handles pricing.",
    }


# ---- H6: what the lead is told ------------------------------------------------------------------------


def lead_message(owner: str | None, team_name: str, when_text: str, language: str = "en") -> str:
    """The message to the lead. It names the salesperson and when they will call; no name is invented."""
    if language == "ta":  # UNVERIFIED wording: have a Tamil speaker check it before it is sent
        who = f"எங்கள் விற்பனை பிரதிநிதி {owner}" if owner else f"எங்கள் {team_name}"
        return f"நன்றி! {who} உங்களை அழைப்பார்: {when_text}."
    who = f"our salesperson {owner}" if owner else f"our {team_name}"
    tail = "" if owner else " We will share the salesperson's name as soon as it is assigned."
    return f"Thank you! {who[0].upper() + who[1:]} will call you {when_text}.{tail}"
