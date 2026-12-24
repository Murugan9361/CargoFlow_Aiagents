"""Times as the owner reads them: Indian Standard Time, with no daylight saving."""

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def ist_stamp(moment: datetime | None) -> str:
    """"22 Dec, 4:52 pm IST" from a stored time. Columns hold naive UTC, so a time without a zone is UTC."""
    if moment is None:
        return ""
    local = (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(IST)
    return f"{local.day} {_MONTHS[local.month - 1]}, {local.hour % 12 or 12}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'} IST"
