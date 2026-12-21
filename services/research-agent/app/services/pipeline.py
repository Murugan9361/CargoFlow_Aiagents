"""One research run: search, dedupe, enrich, contacts, signals, fit check, status, publish."""
import hashlib
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum

from redis.asyncio import Redis
from sqlalchemy import Engine, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError
from cargoflow_shared.db import utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType
from cargoflow_shared.llm import LLMClient

from app import models as m
from app.adapters import Contact, Enrichment, ProviderAccessError, RawCompany, ResearchAdapter
from app.adapters.mock import MockApolloAdapter, MockVibeProspectingAdapter
from app.config import ICP, SERVICE_NAME, Settings
from app.services import dedupe, fit, privacy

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


def make_adapters(settings: Settings, run_id: int) -> list[ResearchAdapter]:
    if settings.adapter_mode != "mock":
        # Never fall back to invented companies. Real runs go through app/services/web_pipeline.py.
        raise RuntimeError(f"mock companies cannot be generated in {settings.adapter_mode!r} mode")
    return [MockApolloAdapter(run_id), MockVibeProspectingAdapter(run_id)]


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


def unfinished_companies(
    session: Session, adapter_mode: str, sources: Sequence[str]
) -> list[m.CompanyFound]:
    """Companies an earlier run found but did not finish, and that still have attempts left."""
    return list(
        session.scalars(
            select(m.CompanyFound)
            .join(m.ResearchRun, m.ResearchRun.id == m.CompanyFound.run_id)
            .where(
                m.CompanyFound.state.in_([State.PENDING, State.FAILED]),
                m.CompanyFound.attempts < MAX_ATTEMPTS,
                m.CompanyFound.source.in_(sources),
                m.ResearchRun.adapter_mode == adapter_mode,
            )
            .order_by(m.CompanyFound.id)
        )
    )


def record_found(
    session: Session,
    run: m.ResearchRun,
    adapter: ResearchAdapter,
    found: Sequence[RawCompany],
    index: dedupe.DedupeIndex,
    resuming: set[tuple[str, str]],
) -> list[int]:
    """Saves one search's companies before any of them is paid for. Returns the ids to process."""
    unfinished = set(
        session.scalars(
            select(m.CompanyFound.external_id).where(
                m.CompanyFound.source == adapter.name,
                m.CompanyFound.state.in_([State.PENDING, State.FAILED]),
            )
        )
    )
    new: list[int] = []
    for raw in found:
        if raw.external_id in unfinished or (adapter.name, raw.external_id) in resuming:
            continue  # the same company again; it already has a row and is retried from there
        match = index.find(raw.name, raw.city, raw.domain, raw.gst_number, raw.phone)
        company = m.CompanyFound(
            run_id=run.id, source=adapter.name, external_id=raw.external_id, name=raw.name, city=raw.city,
            domain=raw.domain, gst_number=raw.gst_number, phone=raw.phone, found_at=raw.found_at or utcnow(),
        )
        if not match:
            company.state, company.stage = State.PENDING, Stage.FOUND
        session.add(company)
        session.flush()
        if match:
            session.add(m.DuplicateMatch(company_id=company.id, matched_company_id=match.company_id, matched_on=match.matched_on))
            session.add(m.ResearchResult(company_id=company.id, run_id=run.id, status=fit.Status.DUPLICATE))
        else:
            index.add(company.id, raw.name, raw.city, raw.domain, raw.gst_number, raw.phone)
            unfinished.add(raw.external_id)
            new.append(company.id)
    session.commit()
    return new


def _unique(contacts: Sequence[Contact]) -> list[Contact]:
    seen: dict[tuple[str, ...], Contact] = {}
    for c in contacts:
        key = (c.name.casefold(), c.role.casefold(), (c.email or "").casefold(), dedupe.normalize_phone(c.phone) or "")
        seen.setdefault(key, c)
    return list(seen.values())


async def process_company(
    session: Session,
    run: m.ResearchRun,
    adapter: ResearchAdapter,
    company_id: int,
    guard: CreditGuard,
    llm: LLMClient,
    icp: ICP,
    settings: Settings,
    redis: Redis,
    prefix: str,
) -> None:
    """Takes one saved company to a result, committing after every paid step.

    Steps already saved by an earlier attempt are read back instead of being bought again.
    """
    company = session.get_one(m.CompanyFound, company_id)
    raw = RawCompany(
        external_id=company.external_id, name=company.name, city=company.city, domain=company.domain,
        gst_number=company.gst_number, phone=company.phone, found_at=company.found_at,
    )

    if company.stage == Stage.FOUND:
        guard.spend(adapter, "enrich")
        fetched = await adapter.enrich(raw)
        session.add(
            m.CompanyEnrichment(
                company_id=company.id, city=fetched.city, branches=fetched.branches, staff_size=fetched.staff_size,
                website=fetched.website, business_type=fetched.business_type,
            )
        )
        for kind, evidence in fit.detect_signals(fetched):
            session.add(m.BuyingSignal(company_id=company.id, kind=kind, evidence=evidence, source=adapter.name))
        company.extra = {"job_posts": fetched.job_posts, "news": fetched.news}
        company.stage = Stage.ENRICHED
        session.commit()

    saved = session.get_one(m.CompanyEnrichment, company.id)
    extra = company.extra or {}
    enrichment = Enrichment(
        city=saved.city, branches=saved.branches, staff_size=saved.staff_size, business_type=saved.business_type,
        website=saved.website, job_posts=extra.get("job_posts", []), news=extra.get("news", []),
    )
    signals = fit.detect_signals(enrichment)
    hard = fit.outside_hard_rules(enrichment, icp)

    contacts: list[Contact] = []
    if hard:
        result = fit.FitResult(fit=False, reasons=hard)  # no contact lookup or LLM call is paid for
    else:
        if company.stage == Stage.ENRICHED:
            guard.spend(adapter, "contacts")
            found = await privacy.without_suppressed(redis, prefix, _unique(await adapter.find_contacts(raw)))
            for c in found:
                session.add(
                    m.DecisionMaker(
                        company_id=company.id, name=c.name, role=c.role, phone=c.phone, email=c.email,
                        phone_verified=c.phone_verified, email_verified=c.email_verified,
                        source=adapter.name, sourced_on=utcnow().date(),
                    )
                )
            company.stage = Stage.CONTACTS
            session.commit()
            await audit(redis, prefix, "contact_lookup", run_id=run.id, provider=adapter.name,
                        external_id=raw.external_id, contacts=len(found))
        stored = session.scalars(
            select(m.DecisionMaker).where(m.DecisionMaker.company_id == company.id).order_by(m.DecisionMaker.id)
        )
        # Checked again on a retry: someone may have asked to be deleted since they were saved.
        contacts = await privacy.without_suppressed(
            redis, prefix, [Contact(d.name, d.role, d.phone, d.email, d.phone_verified, d.email_verified) for d in stored]
        )
        result = await fit.check_fit(llm, icp, raw.name, enrichment, signals)

    status = fit.decide_status(result, hard, contacts, require_verified_phone=settings.require_verified_phone)
    saved.business_type = saved.business_type or result.business_type
    session.add(m.ResearchResult(company_id=company.id, run_id=run.id, status=status, fit=result.model_dump()))
    company.state, company.error = State.SUCCEEDED, None
    session.commit()


def describe(exc: Exception) -> str:
    """Adapter messages are written by us. Other exception text can contain names or numbers."""
    return str(exc) if isinstance(exc, AdapterError) else type(exc).__name__


class Attempts:
    """Runs searches and companies one at a time, containing each failure to its own item."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.succeeded = 0
        self.failed = 0
        self.searches_failed = 0
        self.in_a_row = 0

    def _failure(self, exc: Exception) -> None:
        self.in_a_row += 1
        if self.in_a_row >= MAX_CONSECUTIVE_FAILURES:
            raise TooManyFailures(
                f"Stopped after {self.in_a_row} failures in a row. The last one: {describe(exc)}. "
                "Finished companies are saved."
            )

    async def search(self, guard: CreditGuard, adapter: ResearchAdapter, icp: ICP, city: str) -> list[RawCompany] | None:
        guard.spend(adapter, "search")
        try:
            return await adapter.search(icp, city)
        except ProviderAccessError:
            raise
        except AdapterError as exc:
            log.warning("search failed", extra={"provider": adapter.name, "city": city, "error": describe(exc)})
            self.searches_failed += 1
            self._failure(exc)
            return None

    async def company(self, company_id: int, work) -> None:
        try:
            await work
        except (BudgetExceeded, ProviderAccessError, SQLAlchemyError):
            raise  # not this company's fault: it stays as it is and no attempt is counted
        except Exception as exc:
            self.session.rollback()
            company = self.session.get_one(m.CompanyFound, company_id)
            company.state, company.error = State.FAILED, describe(exc)
            company.attempts += 1
            self.session.commit()
            log.warning("company failed", extra={"company_id": company_id, "error": describe(exc)})
            self.failed += 1
            self._failure(exc)
        else:
            self.succeeded += 1
            self.in_a_row = 0

    def outcome(self) -> tuple[str, str | None]:
        parts = []
        if self.failed:
            noun = "company" if self.failed == 1 else "companies"
            parts.append(f"{self.failed} {noun} could not be finished")
        if self.searches_failed:
            parts.append(f"{self.searches_failed} {'search' if self.searches_failed == 1 else 'searches'} failed")
        if not parts:
            return "completed", None
        status = "failed" if self.failed and not self.succeeded else "completed"
        return status, "; ".join(parts) + ". See the research-agent logs."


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
            "mock": mode == "mock",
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
            index = load_index(session, run.adapter_mode)
            by_source = {a.name: a for a in adapters}
            earlier = unfinished_companies(session, run.adapter_mode, list(by_source))
            resuming = {(c.source, c.external_id) for c in earlier}
            attempts = Attempts(session)

            async def work_on(company_id: int, adapter: ResearchAdapter) -> None:
                await attempts.company(
                    company_id,
                    process_company(session, run, adapter, company_id, guard, llm, icp, settings, redis, prefix),
                )

            # Companies a previous run never got to come first; ones that already failed go last,
            # so a few bad records cannot use up the failure limit before any new work is done.
            retry_last = [(c.id, c.source) for c in earlier if c.state == State.FAILED]
            for company_id, source in [(c.id, c.source) for c in earlier if c.state == State.PENDING]:
                await work_on(company_id, by_source[source])
            for city in icp.cities:
                for adapter in adapters:
                    found = await attempts.search(guard, adapter, icp, city)
                    if found is None:
                        continue
                    new = record_found(session, run, adapter, found, index, resuming)
                    await audit(redis, prefix, "search", run_id=run_id, provider=adapter.name, city=city, found=len(found))
                    for company_id in new:
                        await work_on(company_id, adapter)
            for company_id, source in retry_last:
                await work_on(company_id, by_source[source])
            status, alert = attempts.outcome()
        except (ProviderAccessError, TooManyFailures) as exc:
            session.rollback()
            status, alert = "failed", str(exc)
            log.error("research run stopped", extra={"run_id": run_id, "alert": str(exc)})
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
