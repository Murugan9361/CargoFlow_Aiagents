"""One real-time research run for one city: search, read websites, extract, verify, dedupe, save.

Nothing from the search engine is stored. A row is written only for a company whose name, city,
business type and a contact detail were all confirmed on its own website. Anything less is dropped.
"""
import logging
from collections.abc import Iterator
from dataclasses import replace
from typing import Protocol

from redis.asyncio import Redis
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError
from cargoflow_shared.db import utcnow
from cargoflow_shared.events.bus import EventBus

from app import models as m
from app.adapters import Contact, ProviderAccessError, QuotaExhausted
from app.adapters.web.extract import Claim
from app.adapters.web.fetch import FetchError, Site, domain_of
from app.config import SERVICE_NAME, Settings
from app.services import dedupe, fit, pipeline, privacy, verify

log = logging.getLogger(__name__)

SOURCE = "web"
QUERIES = (
    "freight forwarding company in {city} India",
    "customs house agent CHA company in {city} India",
    "NVOCC company in {city} India",
    "3PL third party logistics company in {city} India",
    "international freight forwarders {city} contact",
    "customs clearance agents {city} contact",
)
RESULT_PAGES = 5
# A hard ceiling. WEB_MAX_COMPANIES_PER_RUN can lower it but not raise it.
MAX_COMPANIES_PER_RUN = 10
MAX_SEARCH_FAILURES_IN_A_ROW = 3


class Search(Protocol):
    async def search(self, query: str, page: int) -> list[str]: ...


class Fetcher(Protocol):
    async def read_site(self, url: str) -> Site: ...


class Extractor(Protocol):
    async def extract(self, site: Site) -> Claim: ...


class Budget:
    """Every request is recorded before it is made, failed or not, and refused once a limit is reached."""

    def __init__(self, session: Session, settings: Settings, run: m.ResearchRun) -> None:
        self.session, self.run, self.web = session, run, settings.web
        self.this_run = dict.fromkeys(settings.web.per_run_limits(), 0)

    def spend(self, provider: str, operation: str) -> None:
        def refuse(reason: str) -> None:
            raise pipeline.BudgetExceeded(f"Stopped before a {provider} request: {reason}")

        per_run = self.web.per_run_limits()[provider]
        if self.this_run[provider] >= per_run:
            refuse(f"the limit of {per_run} requests in one run has been reached.")
        daily = self.web.daily_limits()[provider]
        if pipeline.credits_used(self.session, provider, is_mock=False, today=True) >= daily:
            refuse(f"the limit of {daily} requests a day has been reached. It resets at 5:30 am IST.")

        self.this_run[provider] += 1
        self.session.add(m.CreditUsage(run_id=self.run.id, provider=provider, operation=operation, credits=1, is_mock=False))
        self.session.commit()


def queries(city: str) -> Iterator[tuple[str, int]]:
    # Page by page across all business types, so a small run is not all freight forwarders.
    for page in range(RESULT_PAGES):
        for template in QUERIES:
            yield template.format(city=city), page


async def _without_suppressed_contacts(redis: Redis, prefix: str, company: verify.Company) -> verify.Company:
    async def allowed(contact: Contact) -> bool:
        return bool(await privacy.without_suppressed(redis, prefix, [contact]))

    emails = [e for e in company.emails if await allowed(Contact("", "", email=e[0]))]
    phones = [p for p in company.phones if await allowed(Contact("", "", phone=p[0]))]
    return replace(company, emails=emails, phones=phones)


def _save(
    session: Session, run: m.ResearchRun, index: dedupe.DedupeIndex, city: str, site: Site, company: verify.Company
) -> bool:
    """Saves the company and its result in one transaction. Returns False if it was a duplicate."""
    saved_city = city if company.city_source else None
    match = index.find(company.name, saved_city, site.domain, None, None)
    row = m.CompanyFound(
        run_id=run.id, source=SOURCE, external_id=site.domain[:128], name=company.name, city=saved_city,
        domain=site.domain, phone=company.phones[0][0] if company.phones else None,
        extra=company.evidence(city),
    )
    if not match:
        row.state = pipeline.State.SUCCEEDED
    session.add(row)
    session.flush()
    if match:
        session.add(m.DuplicateMatch(company_id=row.id, matched_company_id=match.company_id, matched_on=match.matched_on))
        status = fit.Status.DUPLICATE.value
    else:
        session.add(
            m.CompanyEnrichment(
                company_id=row.id, city=saved_city, website=company.website[:255], business_type=company.business_type
            )
        )
        status = company.status()
    session.add(m.ResearchResult(company_id=row.id, run_id=run.id, status=status))
    session.commit()
    if not match:
        index.add(row.id, company.name, saved_city, site.domain, None, None)
    return not match


async def _discover(
    session: Session, run: m.ResearchRun, settings: Settings, city: str, redis: Redis, prefix: str,
    search: Search, fetcher: Fetcher, extractor: Extractor,
) -> str | None:
    """Returns a message for the user, or None if there is nothing to report."""
    budget = Budget(session, settings, run)
    index = pipeline.load_index(session, run.adapter_mode)
    seen: set[str] = set()
    saved = 0
    sites_read = 0
    max_companies = min(settings.web.max_companies_per_run, MAX_COMPANIES_PER_RUN)
    search_failures = 0
    ai_failures = 0

    for number, (query, page) in enumerate(queries(city)):
        if saved >= max_companies or number >= settings.web.max_searches_per_run:
            break
        budget.spend("searxng", "search")
        try:
            urls = await search.search(query, page)
        except ProviderAccessError:
            raise
        except AdapterError as exc:
            search_failures += 1
            if search_failures >= MAX_SEARCH_FAILURES_IN_A_ROW:
                raise pipeline.TooManyFailures(
                    f"Web search is not working: {exc}. No companies were made up to fill the gap."
                ) from None
            continue
        search_failures = 0

        for url in urls:
            if saved >= max_companies:
                break
            domain = domain_of(url)
            if not verify.is_company_domain(domain) or domain in seen or domain in index.domains:
                continue
            seen.add(domain)
            if sites_read >= settings.web.max_sites_per_run:
                raise pipeline.BudgetExceeded(
                    f"Stopped after opening {sites_read} websites, the limit for one run. Verified companies were kept."
                )
            sites_read += 1
            try:
                site = await fetcher.read_site(url)
            except FetchError:
                continue
            if site.domain != domain:  # redirected somewhere else
                if not verify.is_company_domain(site.domain) or site.domain in seen or site.domain in index.domains:
                    continue
                seen.add(site.domain)
            if verify.precheck(site):
                continue

            if settings.web.extractor == "openrouter":
                budget.spend("openrouter", "extract")
            try:
                claim = await extractor.extract(site)
            except ProviderAccessError:
                raise
            except AdapterError as exc:
                ai_failures += 1
                if ai_failures >= pipeline.MAX_CONSECUTIVE_FAILURES:
                    raise pipeline.TooManyFailures(
                        f"Stopped after {ai_failures} AI failures in a row. The last one: {exc}"
                    ) from None
                continue
            ai_failures = 0

            company = verify.check(site, claim, city)
            if company is None:
                continue
            company = await _without_suppressed_contacts(redis, prefix, company)
            if company.status() != verify.ENRICHED:
                continue
            if _save(session, run, index, city, site, company):
                saved += 1

    await pipeline.audit(redis, prefix, "web_search_finished", run_id=run.id, city=city, saved=saved)
    return None if saved else f"No new companies could be verified in {city}."


async def execute_web_run(
    engine: Engine, run_id: int, settings: Settings, city: str, redis: Redis,
    search: Search, fetcher: Fetcher, extractor: Extractor, prefix: str = "cargoflow",
) -> None:
    bus = EventBus(redis, SERVICE_NAME, prefix=prefix)
    with Session(engine) as session:
        run = session.get_one(m.ResearchRun, run_id)
        status, alert = "completed", None
        try:
            if run.adapter_mode != "web":
                raise RuntimeError("a web run needs adapter_mode 'web'")
            await pipeline.audit(redis, prefix, "run_started", run_id=run_id, trigger=run.trigger, city=city)
            alert = await _discover(session, run, settings, city, redis, prefix, search, fetcher, extractor)
        except (QuotaExhausted, pipeline.BudgetExceeded) as exc:
            session.rollback()
            status, alert = "budget_stopped", str(exc)
        except (ProviderAccessError, pipeline.TooManyFailures) as exc:
            session.rollback()
            status, alert = "failed", str(exc)
        except Exception as exc:
            session.rollback()
            status, alert = "failed", f"{type(exc).__name__}. See the research-agent logs."
            log.exception("web research run failed", extra={"run_id": run_id})

        try:
            published = await pipeline.publish_pending(session, bus)
            await pipeline.audit(redis, prefix, "run_finished", run_id=run_id, status=status, published=published)
        except Exception:
            session.rollback()
            status, alert = "failed", "Events or the audit log could not be written. See the logs."
            log.exception("could not publish research events", extra={"run_id": run_id})
        run.status, run.alert, run.finished_at = status, alert, utcnow()
        session.commit()
