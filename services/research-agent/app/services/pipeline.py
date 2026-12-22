"""Shared pieces of a research run: the audit log, credit limits and the duplicate index."""
import logging
from datetime import UTC, datetime
from enum import StrEnum

from redis.asyncio import Redis
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow

from app import models as m
from app.config import SERVICE_NAME
from app.services import dedupe, fit

log = logging.getLogger(__name__)

# A company that fails this many times is left as failed, so it cannot keep costing credits.
MAX_ATTEMPTS = 3
# This many failures with no success between them means something bigger is wrong: stop the run.
MAX_CONSECUTIVE_FAILURES = 5


class State(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Stage(StrEnum):
    """The last step whose output is saved. A retry starts after it."""

    FOUND = "found"
    ENRICHED = "enriched"
    CONTACTS = "contacts"


class TooManyFailures(Exception):
    pass



class BudgetExceeded(Exception):
    pass


def credits_used(session: Session, provider: str, is_mock: bool, today: bool = False) -> int:
    """Credits recorded so far this month, or so far today (UTC) if `today`."""
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    if not today:
        start = start.replace(day=1)
    total = session.scalar(
        select(func.coalesce(func.sum(m.CreditUsage.credits), 0)).where(
            m.CreditUsage.provider == provider,
            m.CreditUsage.is_mock == is_mock,
            m.CreditUsage.created_at >= start,
        )
    )
    return int(total or 0)


def audit_stream(prefix: str) -> str:
    return f"{prefix}:audit:{SERVICE_NAME}"


async def audit(redis: Redis, prefix: str, action: str, **fields: object) -> None:
    """Ids and counts only. No names, phone numbers or emails go into the audit log."""
    entry = {"action": action, "at": datetime.now(UTC).isoformat()}
    entry |= {k: str(v) for k, v in fields.items()}
    await redis.xadd(audit_stream(prefix), entry)


def load_index(session: Session, adapter_mode: str) -> dedupe.DedupeIndex:
    """Every company we know that is not itself a duplicate, including unfinished ones.

    Only companies from runs in the same mode: a made-up company must never hide a real one.
    """
    index = dedupe.DedupeIndex()
    rows = session.execute(
        select(m.CompanyFound)
        .join(m.ResearchRun, m.ResearchRun.id == m.CompanyFound.run_id)
        .outerjoin(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(
            m.ResearchRun.adapter_mode == adapter_mode,
            or_(
                m.ResearchResult.status != fit.Status.DUPLICATE,
                m.CompanyFound.state.in_([State.PENDING, State.FAILED]),
            )
        )
        .order_by(m.CompanyFound.id)
    ).scalars()
    for c in rows:
        address = (((c.extra or {}).get("fields") or {}).get("address") or {}).get("value")
        index.add(c.id, c.name, c.city, c.domain, c.gst_number, c.phone, address)
    return index
