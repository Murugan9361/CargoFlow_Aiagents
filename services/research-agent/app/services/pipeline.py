"""One research run: search, dedupe, enrich, contacts, signals, fit check, status, publish."""
import hashlib
import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType
from cargoflow_shared.llm import LLMClient

from app import models as m
from app.adapters import Contact, RawCompany, ResearchAdapter
from app.adapters.apollo import ApolloAdapter
from app.adapters.mock import MockApolloAdapter, MockVibeProspectingAdapter
from app.adapters.vibe import VibeProspectingAdapter
from app.config import ICP, SERVICE_NAME, Settings
from app.services import dedupe, fit, privacy

log = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    pass


class CreditGuard:
    """Checks the month's usage before every paid call, and records the call before it is made."""

    def __init__(self, session: Session, settings: Settings, run: m.ResearchRun) -> None:
        self.session, self.settings, self.run = session, settings, run

    def spend(self, adapter: ResearchAdapter, operation: str) -> None:
        provider = adapter.name
        budget = self.settings.budgets.get(provider)
        if adapter.is_mock:
            cost = 1
        else:
            configured = self.settings.costs.get(provider, {}).get(operation)
            if budget is None or configured is None:
                prefix = provider.upper()
                raise BudgetExceeded(
                    f"{prefix}_CREDIT_BUDGET and {prefix}_COST_{operation.upper()} must be set "
                    "before a live call. Nothing was spent."
                )
            cost = configured
        if budget is not None:
            used = credits_used(self.session, provider, adapter.is_mock)
            if used + cost > budget:
                raise BudgetExceeded(
                    f"Stopped before a {provider} {operation} call: {used} of {budget} credits used "
                    f"this month, and the call needs {cost}."
                )
        self.session.add(
            m.CreditUsage(run_id=self.run.id, provider=provider, operation=operation, credits=cost, is_mock=adapter.is_mock)
        )
        self.session.commit()


def credits_used(session: Session, provider: str, is_mock: bool) -> int:
    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = session.scalar(
        select(func.coalesce(func.sum(m.CreditUsage.credits), 0)).where(
            m.CreditUsage.provider == provider,
            m.CreditUsage.is_mock == is_mock,
            m.CreditUsage.created_at >= month_start,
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


def make_adapters(settings: Settings, run_id: int) -> list[ResearchAdapter]:
    if settings.adapter_mode == "live":
        return [ApolloAdapter(), VibeProspectingAdapter()]
    return [MockApolloAdapter(run_id), MockVibeProspectingAdapter(run_id)]


def load_index(session: Session) -> dedupe.DedupeIndex:
    index = dedupe.DedupeIndex()
    rows = session.execute(
        select(m.CompanyFound)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.ResearchResult.status != fit.Status.DUPLICATE)
    ).scalars()
    for c in rows:
        index.add(c.id, c.name, c.city, c.domain, c.gst_number, c.phone)
    return index


async def process_company(
    session: Session,
    run: m.ResearchRun,
    adapter: ResearchAdapter,
    raw: RawCompany,
    index: dedupe.DedupeIndex,
    guard: CreditGuard,
    llm: LLMClient,
    icp: ICP,
    redis: Redis,
    prefix: str,
) -> None:
    """Stores one company with its result, in one commit (credit rows are committed as they happen)."""
    match = index.find(raw.name, raw.city, raw.domain, raw.gst_number, raw.phone)
    enrichment = None
    contacts: list[Contact] = []
    signals: list[tuple[str, str]] = []
    result: fit.FitResult | None = None

    if match:
        status = fit.Status.DUPLICATE
    else:
        guard.spend(adapter, "enrich")
        enrichment = await adapter.enrich(raw)
        signals = fit.detect_signals(enrichment)
        hard = fit.outside_hard_rules(enrichment, icp)
        if hard:
            result = fit.FitResult(fit=False, reasons=hard)  # no contact lookup or LLM call is paid for
        else:
            guard.spend(adapter, "contacts")
            contacts = await adapter.find_contacts(raw)
            contacts = await privacy.without_suppressed(redis, prefix, contacts)
            await audit(redis, prefix, "contact_lookup", run_id=run.id, provider=adapter.name,
                        external_id=raw.external_id, contacts=len(contacts))
            result = await fit.check_fit(llm, icp, raw.name, enrichment, signals)
        status = fit.decide_status(result, hard, contacts)

    company = m.CompanyFound(
        run_id=run.id, source=adapter.name, external_id=raw.external_id, name=raw.name, city=raw.city,
        domain=raw.domain, gst_number=raw.gst_number, phone=raw.phone, found_at=raw.found_at or utcnow(),
    )
    session.add(company)
    session.flush()
    if match:
        session.add(m.DuplicateMatch(company_id=company.id, matched_company_id=match.company_id, matched_on=match.matched_on))
    if enrichment:
        session.add(
            m.CompanyEnrichment(
                company_id=company.id, city=enrichment.city, branches=enrichment.branches,
                staff_size=enrichment.staff_size, website=enrichment.website,
                business_type=enrichment.business_type or (result.business_type if result else None),
            )
        )
    for c in contacts:
        session.add(
            m.DecisionMaker(
                company_id=company.id, name=c.name, role=c.role, phone=c.phone, email=c.email,
                phone_verified=c.phone_verified, email_verified=c.email_verified,
                source=adapter.name, sourced_on=utcnow().date(),
            )
        )
    for kind, evidence in signals:
        session.add(m.BuyingSignal(company_id=company.id, kind=kind, evidence=evidence, source=adapter.name))
    session.add(
        m.ResearchResult(company_id=company.id, run_id=run.id, status=status,
                         fit=result.model_dump() if result else None)
    )
    session.commit()
    if not match:
        index.add(company.id, raw.name, raw.city, raw.domain, raw.gst_number, raw.phone)


async def publish_pending(session: Session, bus: EventBus) -> int:
    """Publishes every Enriched result that has not been published yet.

    Idempotency keys are derived from the company id, so if the process dies between
    publishing and saving published_at, consumers drop the repeat.
    """
    rows = session.execute(
        select(m.ResearchResult, m.CompanyFound, m.CompanyEnrichment, m.ResearchRun.adapter_mode)
        .join(m.CompanyFound, m.CompanyFound.id == m.ResearchResult.company_id)
        .outerjoin(m.CompanyEnrichment, m.CompanyEnrichment.company_id == m.CompanyFound.id)
        .join(m.ResearchRun, m.ResearchRun.id == m.ResearchResult.run_id)
        .where(m.ResearchResult.status == fit.Status.ENRICHED, m.ResearchResult.published_at.is_(None))
    ).all()
    for result, company, enrichment, mode in rows:
        # No personal data in the payload: event streams outlive a delete-my-data request.
        payload = {
            "company_id": company.id,
            "company_name": company.name,
            "city": company.city,
            "business_type": enrichment.business_type if enrichment else None,
            "mock": mode != "live",
        }
        for event_type in (EventType.ACCOUNT_READY, EventType.LEAD_CREATED):
            key = hashlib.sha256(f"{event_type}:{company.id}:{company.external_id}".encode()).hexdigest()
            await bus.publish(Event(type=event_type, source=SERVICE_NAME, payload=payload, idempotency_key=key))
        result.published_at = utcnow()
        session.commit()
    return len(rows)


async def execute_run(
    engine: Engine,
    run_id: int,
    settings: Settings,
    icp: ICP,
    redis: Redis,
    llm: LLMClient,
    adapters: Sequence[ResearchAdapter] | None = None,
    prefix: str = "cargoflow",
) -> None:
    bus = EventBus(redis, SERVICE_NAME, prefix=prefix)
    owned: Sequence[ResearchAdapter] = ()
    with Session(engine) as session:
        run = session.get_one(m.ResearchRun, run_id)
        # The outcome is only written once events are out: publishing commits this session,
        # and the run must keep reading as "running" until then.
        status, alert = "completed", None
        try:
            if adapters is None:
                adapters = owned = make_adapters(settings, run_id)
            await audit(redis, prefix, "run_started", run_id=run_id, trigger=run.trigger)
            guard = CreditGuard(session, settings, run)
            index = load_index(session)
            for city in icp.cities:
                for adapter in adapters:
                    guard.spend(adapter, "search")
                    found = await adapter.search(icp, city)
                    await audit(redis, prefix, "search", run_id=run_id, provider=adapter.name, city=city, found=len(found))
                    for raw in found:
                        await process_company(session, run, adapter, raw, index, guard, llm, icp, redis, prefix)
        except BudgetExceeded as exc:
            session.rollback()
            status, alert = "budget_stopped", str(exc)
            log.error("credit budget guard stopped the run", extra={"run_id": run_id, "alert": str(exc)})
        except Exception as exc:
            session.rollback()
            status, alert = "failed", f"{type(exc).__name__}. See the research-agent logs."
            log.exception("research run failed", extra={"run_id": run_id})
        finally:
            for adapter in owned:
                await adapter.aclose()

        try:
            # Companies finished before a stop or failure are still valid, so they are published.
            published = await publish_pending(session, bus)
            await audit(redis, prefix, "run_finished", run_id=run_id, status=status, published=published)
        except Exception:
            session.rollback()
            status, alert = "failed", "Events or the audit log could not be written. See the logs."
            log.exception("could not publish research events", extra={"run_id": run_id})
        run.status, run.alert, run.finished_at = status, alert, utcnow()
        session.commit()
