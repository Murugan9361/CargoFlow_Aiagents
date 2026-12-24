"""One real-time research run: find websites, read them, verify, dedupe, save.

Nothing from the search engine is stored as a fact. An organisation whose name, place, kind and a contact detail
are confirmed on its own website is saved as Enriched; one whose name and website are confirmed but which is
missing a proof is saved as "Needs review" and can never be approved. Lists, rankings and directories are read
for names only (app/services/listings.py). A large request is collected in batches, each of which can be approved
on its own.
"""
import asyncio
import json
import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import islice
from typing import Any, Protocol
from urllib.parse import urlsplit

from redis.asyncio import Redis
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError
from cargoflow_shared.db import utcnow

from app import chatlog, geo, modelstate, sources
from app import models as m
from app.adapters import Contact, ProviderAccessError, QuotaExhausted
from app.adapters.web.fetch import FetchError, Site, domain_of
from app.adapters.web.rules import _belongs_to
from app.adapters.web.sources import Candidate, DiscoverySource, GivenWebsites, SearchSource
from app.config import SERVICE_NAME, Settings
from app.brief import BRIEF_KEYS, SearchBrief
from app.services import contacts, dedupe, fit, gate, general, listings, model_contacts, pipeline, privacy, rankings, review, verify

log = logging.getLogger(__name__)
timing = logging.getLogger("timing")

SOURCE = "web"
RESULT_PAGES = 5
WEBSITES_AT_ONCE = 6
MAX_SEARCH_FAILURES_IN_A_ROW = 3


class Search(Protocol):
    async def search(self, query: str, page: int) -> list[str]: ...


class Fetcher(Protocol):
    async def read_site(self, url: str) -> Site: ...


class Budget:
    """Every request is recorded before it is made, failed or not, and refused once a limit is reached."""

    def __init__(self, session: Session, settings: Settings, run: m.ResearchRun, batches: int = 1) -> None:
        self.session, self.run, self.web = session, run, settings.web
        self.limits = settings.web.per_run_limits(batches)
        self.this_run = dict.fromkeys(self.limits, 0)

    def spend(self, provider: str, operation: str) -> None:
        def refuse(reason: str) -> None:
            raise pipeline.BudgetExceeded(f"Stopped before a {provider} request: {reason}")

        per_run = self.limits[provider]
        if self.this_run[provider] >= per_run:
            refuse(f"the limit of {per_run} requests in one run has been reached.")
        daily = self.web.daily_limits()[provider]
        if pipeline.credits_used(self.session, provider, is_mock=False, today=True) >= daily:
            refuse(f"the limit of {daily} requests a day has been reached. It resets at midnight UTC.")

        self.this_run[provider] += 1
        self.session.add(m.CreditUsage(run_id=self.run.id, provider=provider, operation=operation, credits=1, is_mock=False))
        self.session.commit()


def queries(city: str | None, brief: SearchBrief, batches: int = 1) -> Iterator[tuple[str, int]]:
    """Page by page across all the ways of asking, so a small run does not use up one query's later pages first."""
    templates = general.queries(brief, city)
    for page in range(RESULT_PAGES * max(1, batches)):
        for query in templates:
            yield query, page


async def _without_suppressed_contacts(redis: Redis, prefix: str, company: verify.Company) -> verify.Company:
    async def allowed(contact: Contact) -> bool:
        return bool(await privacy.without_suppressed(redis, prefix, [contact]))

    emails = [e for e in company.emails if await allowed(Contact("", "", email=e[0]))]
    phones = [p for p in company.phones if await allowed(Contact("", "", phone=p[0]))]
    kept_emails, kept_phones = {e[0] for e in emails}, {p[0] for p in phones}
    return replace(
        company, emails=emails, phones=phones,
        email_hits=tuple(h for h in company.email_hits if h.value in kept_emails),
        phone_hits=tuple(h for h in company.phone_hits if h.value in kept_phones),
    )


def _save(
    session: Session, run: m.ResearchRun, index: dedupe.DedupeIndex, city: str | None, site: Site,
    company: verify.Company, evidence: dict[str, Any] | None = None,
) -> bool:
    """Saves the company and its result in one transaction. Returns False if it was a duplicate."""
    evidence = evidence if evidence is not None else company.evidence(city)
    saved_city = city if company.city_source and company.location_verified else None
    phone = company.phones[0][0] if company.phones else None
    address = evidence["fields"]["address"]["value"]
    match = index.find(company.name, saved_city, site.domain, None, phone, address)
    row = m.CompanyFound(
        run_id=run.id, source=SOURCE, external_id=site.domain[:128], name=company.name, city=saved_city,
        domain=site.domain, phone=phone,
        extra=evidence,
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
        index.add(row.id, company.name, saved_city, site.domain, None, phone, address)
    return not match


# The steps of a search for a chosen kind of organisation, in the order they run.
STEPS = ("discover", "websites", "verify", "dedupe", "prepare")
MAX_CANDIDATES = 150  # for each batch of a run
MODEL_BATCH = 12  # organisations in the one batched contact-extraction call

# Pages that are articles or lists about organisations, not an organisation's own pages.
_ARTICLE = re.compile(
    r"/(?:blogs?|news|articles?|posts?|guides?|directory|listings?|rankings?|top-\d+|best-|list-of)\b|"
    r"/(?:top|best)-\d*-?[a-z-]+|/[a-z]+(?:-[a-z]+)?-in-[a-z-]+/?$",
    re.I,
)


def looks_like_article(url: str | None) -> bool:
    return bool(url and _ARTICLE.search(urlsplit(url).path))


@dataclass
class _Lead:
    """One candidate as it moves through the steps."""

    source: str
    url: str | None
    domain: str | None  # the organisation's own
    row_id: int = 0  # its record in research_candidates
    site: Site | None = None
    open_error: str | None = None
    tried: bool = False  # its website was actually requested (not switched off, not over the run's limit)
    company: verify.Company | None = None
    evidence: dict | None = None
    entry: dict = field(default_factory=dict)  # its line in the run's report
    candidate: Candidate | None = None  # how a list, ranking or directory named it, if one did


def _wanted(require: list[str]) -> list[str]:
    """The filters in the words of a sentence: "contact" is an email or a phone."""
    return ["email or phone" if k == "contact" else k for k in require]


def missing_required(require: list[str], fields: dict[str, Any]) -> list[str]:
    """What the owner asked for ("with contact", "with website") that this row's own website does not show."""
    shown = lambda key: (fields.get(key) or {}).get("status") == verify.VERIFIED  # noqa: E731
    return _wanted([k for k in require if not (shown("email") or shown("phone") if k == "contact" else shown(k))])


class HandOffMismatch(RuntimeError):
    """A stage's input does not equal its output plus what it dropped. The run fails instead of saying Done."""


class _Organisations:
    """Turns candidates from any source into saved results, the same way for every kind of organisation.

    Every candidate is a row in research_candidates from the moment it is offered. Each step reads and
    writes that row, so what became of every one of them can always be added up.
    """

    def __init__(
        self, session: Session, run: m.ResearchRun, settings: Settings, city: str | None, redis: Redis,
        prefix: str, fetcher: Fetcher, brief: SearchBrief, limit: int, batches: int = 1,
    ) -> None:
        self.session, self.run, self.web, self.city = session, run, settings.web, city
        self.redis, self.prefix, self.fetcher, self.brief, self.limit = redis, prefix, fetcher, brief, limit
        self.batches = max(1, batches)
        self.max_sites = self.web.max_sites_per_run * self.batches
        self.listings_left = self.web.listing_pages_per_batch * self.batches  # list and directory pages still to read
        self.site_searches_left = self.web.site_searches_per_batch * self.batches
        self.places = general.place_words(brief, city)
        self.index = pipeline.load_index(session, run.adapter_mode)
        self.seen: set[str] = set()
        self.offered: set[str] = set()  # every address already recorded, so a page listed by several queries counts once
        self.saved = self.sites_read = 0
        self.stage_name, self.stage_started = None, 0.0
        self.unopened: list[str] = []  # searched websites that could not be read
        # What the page lists. Names, addresses of pages and outcomes: no contacts.
        self.report: dict[str, Any] = {"found": [], "known": [],
                                       "batches": {"size": self.web.batch_size, "total": self.batches, "wanted": limit}}
        self._blocked = tuple(d.lower() for d in self.web.blocked_domains)
        self.leads: list[_Lead] = []
        self.search: Any = None  # set by the run: used for the "site:domain contact" search
        self.spend: Any = None

    def record(self) -> None:
        # What the run says about the model (basic mode) was written when it started: a fresh report keeps it.
        if "model" not in self.report and (self.run.report or {}).get("model"):
            self.report["model"] = self.run.report["model"]
        self.run.report = json.loads(json.dumps(self.report))
        self.session.commit()

    def blocked(self, domain: str | None) -> bool:
        """A directory, news, social, Q&A or aggregator site, by the configured list. Decided in code."""
        return bool(domain) and any(domain == d or domain.endswith("." + d) for d in self._blocked)

    # --- the record of every candidate ---

    def track(self, source: str, url: str | None, domain: str | None, *, drop: str | None = None, stage: str = "discover",
              name: str | None = None) -> int:
        row = m.ResearchCandidate(
            run_id=self.run.id, url=(url or "")[:512] or None, domain=(domain or "")[:255] or None, source=source[:64],
            stage=stage, status="dropped" if drop else "found", drop_reason=drop, name=(name or "")[:255] or None,
        )
        self.session.add(row)
        self.session.commit()
        return row.id

    def drop(self, lead: _Lead, stage: str, reason: str) -> None:
        row = self.session.get(m.ResearchCandidate, lead.row_id)
        row.stage, row.status, row.drop_reason = stage, "dropped", reason[:200]
        row.name = (lead.entry.get("name") or row.name or "")[:255] or None
        lead.entry["outcome"], lead.entry["reason"] = "not_confirmed", reason
        self.session.commit()

    def skip(self, source: str, candidate: Candidate, reason: str) -> None:
        """Offered by a source but never looked at, because the run had enough or was stopped."""
        key = candidate.url or "name:" + verify.words(candidate.name or "")
        if key in self.offered:
            return
        self.offered.add(key)
        self.track(source, candidate.url, domain_of(candidate.url or ""), drop=reason, name=candidate.name)

    def resolve_unfinished(self, reason: str) -> int:
        """Candidates still being checked when the run ended are dropped with that reason, never left open."""
        rows = list(self.session.scalars(
            select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == self.run.id, m.ResearchCandidate.status == "found")
        ))
        for row in rows:
            row.stage, row.status, row.drop_reason = "verify", "dropped", reason
        self.session.commit()
        return len(rows)

    def phase(self, **phases: str) -> None:
        """Discover and Verify run together, so each reports its own state."""
        self.report.setdefault("phase", {}).update(phases)
        self.record()

    def live(self, state: "_Live", search: Any, sources: list, failures: list) -> None:
        """What the card shows while the run goes on: time, first row, and which sources answer."""
        now = time.monotonic()
        failed = {label for label, _ in failures}
        listing = []
        for source in sources:
            label = source.label
            if label in failed:
                listing.append({"name": label, "state": "failed", "reason": state.failed.get(label)})
            elif state.offered.get(label):
                listing.append({"name": label, "state": "answering", "results": state.offered[label]})
            else:
                listing.append({"name": label, "state": "waiting"})
        for engine in search.sources() if search is not None and hasattr(search, "sources") else []:
            listing.append({"name": f"Search engine {engine['engine']}", "state": {
                "answering": "answering", "skipped": "skipped", "failing": "failed"}.get(engine["state"], "waiting"),
                "reason": engine["reason"], "results": engine["results"]})
        self.report["sources"] = listing
        self.report["elapsed_s"] = round(now - state.started, 1)
        if state.first_row_at is not None:
            self.report["first_row_s"] = round(state.first_row_at - state.started, 1)
        self.record()

    def _known_already(self, name: str, url: str | None, why: str) -> None:
        if not any(k["name"] == name and k["why"] == why for k in self.report["known"]):
            self.report["known"].append({"name": name, "url": url, "why": why})

    # --- a second pass over a run that already exists ---

    def adopt(self) -> None:
        """Takes over a run's earlier work: what was offered, seen and saved, and what its page already lists."""
        rows = list(self.session.scalars(select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == self.run.id)))
        self.offered |= {r.url for r in rows if r.url}
        self.seen |= {r.domain for r in rows if r.domain}
        self.saved = sum(1 for r in rows if r.status == "saved")
        earlier = self.run.report or {}
        self.report = {**earlier, "found": list(earlier.get("found") or []), "known": list(earlier.get("known") or []),
                       "batches": {"size": self.web.batch_size, "total": self.batches, "wanted": self.limit}}

    def adopt_lead(self, row: m.ResearchCandidate) -> _Lead:
        """A candidate the run already holds, ready to go through the steps again. Its row is left as it was until
        the step actually starts, so a pass that is stopped early changes nothing for the ones it never reached."""
        lead = _Lead(row.source or "Web search", row.url, row.domain, row_id=row.id)
        found = self.report.setdefault("found", [])
        entry = next((e for e in found if e.get("website") == row.url), None)
        if entry is None:
            entry = {"name": row.name, "source": lead.source, "source_url": row.url, "website": row.url}
            found.append(entry)
        lead.entry = entry
        return lead

    def begin(self, lead: _Lead) -> None:
        row = self.session.get(m.ResearchCandidate, lead.row_id)
        row.stage, row.status, row.drop_reason = "verify", "found", None
        lead.entry.update({"website_status": "pending", "outcome": None})
        lead.entry.pop("reason", None)
        self.leads.append(lead)
        self.record()

    async def process(self, lead: _Lead) -> str:
        """Open the website, read its contacts, check it and save it. "saved", "reserve" (passed, but the requested
        number was already reached) or "dropped" (with its reason recorded)."""
        ranked = bool(lead.candidate and lead.candidate.rank)
        if lead.domain is None:  # named by a list or a ranking, and no official website was found for it
            if ranked:
                return self.save_listed(lead, lead.open_error or "no official website was found for it")
            self.drop(lead, "verify", lead.open_error or "no official website was found for it")
            return "dropped"
        await self.open_website(lead)
        if lead.site and not any(contacts.collect(lead.site, self.brief.country)) \
                and general.diagnose(lead.site, self.brief, self.city)[0] is not None:
            await self.contact_search(lead)  # one more search for this site's contact page
        if not await self.check(lead):
            if ranked:  # the ranking names it: kept, as Unverified, with the ranking as its only source
                return self.save_listed(lead, lead.entry.get("reason") or "its website could not be confirmed")
            return "dropped"
        if self.saved >= self.limit:
            # Checked and fine, but the requested number is already met: kept as a reserve, not shown.
            self.drop(lead, "review", "kept in reserve: the requested number was already reached")
            lead.entry["outcome"] = "over_limit"
            return "reserve"
        self.save(lead)
        self.record()
        return "saved"

    def _lead(self, lead: _Lead, name: str | None, source_url: str | None) -> _Lead:
        lead.entry = {
            "name": name, "source": lead.source, "source_url": source_url, "website": lead.url,
            "website_status": "pending" if lead.domain else "none", "outcome": None,
        }  # fmt: skip
        self.report["found"].append(lead.entry)
        self.leads.append(lead)
        self.record()  # the row is on the page as soon as it is found
        return lead

    def step(self, name: str) -> None:
        """Recorded before the step starts, so the page never shows one as done early."""
        now = time.monotonic()
        if self.stage_name:
            timing.info("timing step=stage.%s ms=%d", self.stage_name, round((now - self.stage_started) * 1000))
        self.stage_name, self.stage_started = name, now
        self.run.stage = name
        self.record()

    async def _read(self, url: str, lead: "_Lead") -> Site | None:
        """The website, or None if it cannot or may not be read (the reason is kept on the lead)."""
        if not self.web.websites_enabled:
            lead.open_error = "website reading is switched off"
            return None
        if self.sites_read >= self.max_sites:
            lead.open_error = "the run's limit of websites to open was reached"
            return None
        self.sites_read += 1
        lead.tried = True
        try:
            return await self.fetcher.read_site(url)
        except FetchError as exc:
            lead.open_error = f"website could not be opened ({str(exc)[:80]})"
            return None

    # --- step 1: discover ---

    async def admit(self, source: str, candidate: Candidate) -> tuple["_Lead | None", list[Candidate]]:
        """(the lead to check, more candidates). A list, ranking or directory page gives candidates and is never a
        lead itself; a site that may not be read, a duplicate or an article gives neither (each is recorded)."""
        if candidate.url is None:
            return await self.resolve(source, candidate), []
        url = candidate.url
        domain = domain_of(url or "")
        if url in self.offered:
            return None, []
        self.offered.add(url)
        if sources.never_fetch(domain):
            self.track(source, url, domain, drop="not an organisation's own website (directory, news, social or article)")
            return None, []
        if not verify.is_company_domain(domain, any_organisation=True) or self.blocked(domain) or looks_like_article(url):
            if candidate.via is None and self.listings_left > 0 and self.web.websites_enabled and hasattr(self.fetcher, "read_page"):
                self.listings_left -= 1
                found = await self.mine(url)
                self.track(source, url, domain, drop="a list or directory page: read only for the names on it")
                return None, found
            self.track(source, url, domain, drop="not an organisation's own website (directory, news, social or article)")
            return None, []
        if domain in self.index.domains:
            self._known_already(domain, url, "Saved by an earlier search (same website)")
            self.track(source, url, domain, drop="already saved by an earlier search")
            return None, []
        if domain in self.seen:
            return None, []  # the same website again: one candidate, however many queries list it
        self.seen.add(domain)
        lead = _Lead(source, url, domain, candidate=candidate if candidate.via else None)
        lead.row_id = self.track(source, url, domain)
        return self._lead(lead, candidate.name, candidate.via or url), []

    def candidate(self, source: str, candidate: Candidate) -> "_Lead | None":
        """A candidate that is a website address, admitted without reading anything (used where nothing is awaited)."""
        url, domain = candidate.url, domain_of(candidate.url or "")
        if url in self.offered:
            return None
        self.offered.add(url)
        if not verify.is_company_domain(domain, any_organisation=True) or self.blocked(domain) or looks_like_article(url):
            self.track(source, url, domain, drop="not an organisation's own website (directory, news, social or article)")
            return None
        if domain in self.index.domains:
            self._known_already(domain, url, "Saved by an earlier search (same website)")
            self.track(source, url, domain, drop="already saved by an earlier search")
            return None
        if domain in self.seen:
            return None
        self.seen.add(domain)
        lead = _Lead(source, url, domain)
        lead.row_id = self.track(source, url, domain)
        return self._lead(lead, None, url)

    async def mine(self, url: str) -> list[Candidate]:
        """Reads one list, ranking or directory page for the organisations it names. Nothing on it is kept as a fact."""
        try:
            page = await self.fetcher.read_page(url)
        except (FetchError, AttributeError) as exc:
            self.report.setdefault("listings", []).append({"url": url, "read": False, "reason": str(exc)[:120]})
            return []
        region = self.brief.country or geo.suffix_country(domain_of(page.url) or "")
        found = listings.candidates(page, self.brief, region)
        self.report.setdefault("listings", []).append(
            {"url": page.url, "title": " ".join(page.title.split())[:160], "fetched_at": page.fetched_at, "read": True,
             "names": len(found), "source_type": sources.SECONDARY})
        self.record()
        return found

    async def official_site(self, name: str) -> tuple[str | None, str | None]:
        """(the organisation's own website, None) found by searching for its name, or (None, why not). The address
        must be recognisably that organisation's: a directory's page about it is not its website."""
        if self.search is None or self.spend is None:
            return None, "no official website was found for it (web search is switched off)"
        if self.site_searches_left <= 0:
            return None, "not looked at: the run's limit of searches for official websites was reached"
        self.site_searches_left -= 1
        where = "" if self.brief.world else general.where_words(self.brief, self.city)
        try:
            self.spend("searxng", "search")
            urls = await self.search.search(" ".join(f'"{name}" {where} official website'.split()), 0)
        except (AdapterError, pipeline.BudgetExceeded) as exc:
            return None, f"not looked at: {str(exc)[:120]}"
        for url in urls:
            domain = domain_of(url)
            if domain and verify.is_company_domain(domain, any_organisation=True) and not self.blocked(domain) and _belongs_to(name, domain, self.places):
                parts = urlsplit(url)
                return f"{parts.scheme}://{parts.netloc}/", None
        return None, "no official website was found for it"

    async def resolve(self, source: str, candidate: Candidate) -> "_Lead | None":
        """A name from a list or a ranking, with no link: its official website is searched for."""
        key = "name:" + verify.words(candidate.name or "")
        if key in self.offered or not candidate.name:
            return None
        self.offered.add(key)
        lead = _Lead(source, None, None, candidate=candidate)
        lead.row_id = self.track(source, None, None, name=candidate.name)
        self._lead(lead, candidate.name, candidate.via)
        url, why = await self.official_site(candidate.name)
        row = self.session.get(m.ResearchCandidate, lead.row_id)
        row.name = candidate.name[:255]
        if url is None:
            lead.open_error = why
            self.session.commit()
            return lead
        domain = domain_of(url)
        if domain in self.index.domains:
            self._known_already(candidate.name, url, "Saved by an earlier search (same website)")
            row.url, row.domain = url[:512], domain[:255]
            self.drop(lead, "discover", "already saved by an earlier search")
            return None
        if domain in self.seen:
            self.drop(lead, "discover", "the same website as another candidate of this search")
            return None
        self.seen.add(domain)
        lead.url, lead.domain = url, domain
        row.url, row.domain = url[:512], domain[:255]
        lead.entry |= {"website": url, "website_status": "pending"}
        self.session.commit()
        return lead

    # --- step 2: open the website ---

    async def open_website(self, lead: _Lead) -> None:
        if not lead.domain:
            return
        lead.entry["website_status"] = "processing"
        self.record()
        try:
            await self._open(lead)
        finally:
            if not lead.tried:
                lead.entry["website_status"] = "not_tried"  # reading is off, or the run's limit is reached
            else:
                lead.entry["website_status"] = "opened" if lead.site else "failed"
            self.record()

    async def _open(self, lead: _Lead) -> None:
        site = await self._read(lead.url, lead)
        if site is None:
            if lead.tried:
                self.unopened.append(lead.url)
            return
        if site.domain != lead.domain:  # redirected somewhere else
            if not verify.is_company_domain(site.domain, any_organisation=True) or self.blocked(site.domain):
                lead.open_error = "redirected to a site that is not an organisation's own"
                return
            if site.domain in self.seen or site.domain in self.index.domains:
                lead.open_error = "redirected to a website already in this search or saved before"
                return
            self.seen.add(site.domain)
            lead.domain = site.domain
        lead.site = site

    async def contact_search(self, lead: _Lead) -> None:
        """The site shows no contact: one more search for that domain's contact page, then read what it finds.
        Only pages on the organisation's own domain are read, and robots.txt is obeyed."""
        if not (lead.site and self.search is not None and self.spend is not None):
            return
        if any(contacts.collect(lead.site, self.brief.country)):
            return
        domain = lead.site.domain
        try:
            self.spend("searxng", "search")
            urls = await self.search.search(f"site:{domain} contact", 0)
        except (AdapterError, pipeline.BudgetExceeded):
            return
        have = {p.url for p in lead.site.pages}
        pages = []
        for url in urls:
            if len(pages) >= 2:
                break
            if domain_of(url) != domain or url in have:
                continue
            try:
                pages.append(await self.fetcher.read_page(url))
            except (FetchError, AttributeError):
                continue
        if pages:
            lead.site = Site(domain=domain, pages=(*lead.site.pages, *pages))
            lead.entry["contact_search"] = len(pages)

    async def enrich_with_model(self, provider: Any) -> None:
        """For saved organisations whose pages gave code no email or phone: one batched model call over their
        fetched text. Every value it returns is checked against the page by code before it is kept."""
        todo = []
        for lead in self.leads:
            row_id = lead.entry.get("company_id")
            if not (row_id and lead.site and lead.entry.get("outcome") == "saved"):
                continue
            row = self.session.get(m.CompanyFound, row_id)
            fields = ((row.extra or {}).get("fields") or {}) if row else {}
            if row and row.source == "web" and not (fields.get("email", {}).get("value") or fields.get("phone", {}).get("value")):
                todo.append((lead, row))
        if not todo or provider is None:
            return
        found = await model_contacts.extract_batch(provider, [lead.site for lead, _ in todo][:MODEL_BATCH], self.brief.country)
        for lead, row in todo[:MODEL_BATCH]:
            hits = found.get(lead.site.domain)
            if not hits:
                continue
            emails = sorted((h for h in hits if h.kind == "email"), key=lambda h: not h.role)
            phones = [h for h in hits if h.kind == "phone"]
            evidence = dict(row.extra)
            fields = dict(evidence["fields"])
            for name, group in (("email", emails), ("phone", phones)):
                if group:
                    top = group[0]
                    fields[name] = verify.proof(top.value, top.source_url, fetched_at=top.fetched_at, snippet=top.snippet,
                                                method=top.method, source_type=top.source_type) | \
                        {k: fields[name][k] for k in ("conflicts",) if k in (fields.get(name) or {})}
            evidence["fields"] = fields
            evidence["contacts"] = {"emails": [h.evidence() for h in emails], "phones": [h.evidence() for h in phones]}
            evidence["checked_by"] = "code and model"  # the model only read the page; code checked every value on it
            row.extra = evidence
            if phones:
                row.phone = phones[0].value[:32]
            lead.entry["contact_method"] = "model"
            self.session.commit()

    # --- step 3: verify ---

    async def check(self, lead: _Lead) -> bool:
        """Checks the details and contacts. False if there is nothing that may be saved (and why is recorded)."""
        if lead.site is None:
            self.drop(lead, "verify", lead.open_error or "website could not be opened")
            return False
        company, why = general.diagnose(lead.site, self.brief, self.city)
        lead.company = company
        if company is None:
            self.drop(lead, "verify", why or "not confirmed")
            return False
        lead.entry["name"] = lead.entry["name"] or company.name
        lead.company = await _without_suppressed_contacts(self.redis, self.prefix, company)
        lead.evidence = self.with_secondary(lead, lead.company.evidence(self.city))
        missing = missing_required(self.brief.require, lead.evidence["fields"])
        if missing:
            self.drop(lead, "verify", f"no {' or '.join(missing)} on its website, which you asked for")
            return False
        lead.entry["outcome"] = "checked"
        return True

    def with_secondary(self, lead: _Lead, evidence: dict[str, Any]) -> dict[str, Any]:
        """Adds what a list, ranking or directory said about the organisation, as what it is: a secondary source.
        The same value on its own website is confirmed twice; a value its website does not show is kept as
        "secondary source, unconfirmed"; a different value is shown beside the website's own."""
        company = lead.company
        country = (company.country if company else None) or geo.suffix_country(lead.domain or "") or self.brief.country
        if country:
            basis = "its own website" if company and company.country else (
                "its web address" if geo.suffix_country(lead.domain or "") else "the country that was searched")
            evidence["country"], evidence["country_basis"] = country, basis
        cand = lead.candidate
        if cand is None or not cand.via:
            return evidence
        evidence["found_via"] = {"url": cand.via, "fetched_at": cand.via_fetched_at, "source_type": cand.via_type or sources.SECONDARY,
                                 "snippet": cand.via_snippet}
        if cand.rank:
            evidence["ranking"] = {"value": cand.rank, "source_url": cand.via, "source_type": cand.via_type or sources.SECONDARY,
                                   "fetched_at": cand.via_fetched_at, "snippet": cand.via_snippet, "method": "numbered entry"}
        fields = evidence["fields"]
        for kind, value, snippet in cand.hints:
            if kind not in ("email", "phone"):
                continue
            listed = {"value": value, "source_url": cand.via, "source_type": sources.SECONDARY, "fetched_at": cand.via_fetched_at,
                      "snippet": snippet}
            own = fields.get(kind) or {}
            shown = [own.get("value")] + [h.get("value") for h in (evidence.get("contacts") or {}).get(kind + "s", [])]
            if value in shown:
                fields[kind] = {**own, "also_listed_in": cand.via}
            elif own.get("status") == verify.VERIFIED:
                fields[kind] = {**own, "conflicts": [*own.get("conflicts", []), listed | {"note": sources.UNCONFIRMED}]}
            elif not own.get("value"):
                fields[kind] = verify.proof(value, cand.via, verified=False, fetched_at=cand.via_fetched_at, snippet=snippet,
                                            method="list entry", source_type=sources.SECONDARY)
        return evidence

    # --- step 4: save for review ---

    def _batch(self) -> int:
        return self.saved // max(1, self.web.batch_size) + 1

    def save(self, lead: _Lead) -> None:
        """Saves one organisation, marked as a duplicate if it is already known."""
        evidence = {**(lead.evidence or lead.company.evidence(self.city)), "batch": self._batch()}
        new = _save(self.session, self.run, self.index, self.city, lead.site, lead.company, evidence)
        self.saved += new
        row = self.session.scalar(
            select(m.CompanyFound).where(m.CompanyFound.run_id == self.run.id).order_by(m.CompanyFound.id.desc()).limit(1)
        )
        lead.entry |= {"outcome": "saved" if new else "duplicate", "company_id": row.id}
        cand = self.session.get(m.ResearchCandidate, lead.row_id)
        cand.name, cand.company_id, cand.stage = row.name[:255], row.id, "review"
        if new:
            cand.status = "saved"
        else:
            match = self.session.scalar(select(m.DuplicateMatch).where(m.DuplicateMatch.company_id == row.id))
            other = self.session.get(m.CompanyFound, match.matched_company_id)
            lead.entry |= {"matched_name": other.name, "matched_on": match.matched_on}
            cand.status, cand.drop_reason = "dropped", f"duplicate of {other.name} (same {match.matched_on})"[:200]
        self.session.commit()

    def save_listed(self, lead: _Lead, why: str) -> str:
        """An organisation a published ranking names, whose own website could not be confirmed. It is kept so the
        ranking is shown whole, as Unverified: its only source is the ranking, so it can never be approved."""
        cand = lead.candidate
        name = (cand.name or "")[:255]
        if not name:
            self.drop(lead, "verify", why)
            return "dropped"
        if self.brief.require:  # a list entry has nothing confirmed on a website, so a filter on contacts leaves it out
            self.drop(lead, "verify", f"no {' or '.join(_wanted(self.brief.require))} on its website, which you asked for")
            return "dropped"
        if self.index.find(name, None, None, None, None, None) is not None:
            self.drop(lead, "verify", "already saved by an earlier search")
            return "dropped"
        if self.saved >= self.limit:
            self.drop(lead, "review", "kept in reserve: the requested number was already reached")
            lead.entry["outcome"] = "over_limit"
            return "reserve"
        named = verify.proof(name, cand.via, verified=False, fetched_at=cand.via_fetched_at, snippet=cand.via_snippet,
                             method="numbered entry", source_type=sources.SECONDARY)
        missing = verify.proof(None, None)
        evidence: dict[str, Any] = {
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"), "searched_city": self.city if not self.brief.world else None,
            "searched_for": self.brief.what, "listed_only": True, "listed_reason": why, "batch": self._batch(),
            "contacts": {"emails": [], "phones": []},
            "fields": {"company_name": named, "website": dict(missing), "location": dict(missing), "address": dict(missing),
                       "business_type": verify.proof(self.brief.what, cand.via, verified=False, fetched_at=cand.via_fetched_at,
                                                     snippet=cand.via_snippet, method="numbered entry", source_type=sources.SECONDARY),
                       "email": dict(missing), "phone": dict(missing)},
        }
        evidence = self.with_secondary(lead, evidence)
        if lead.url:
            evidence["fields"]["website"] = verify.proof(lead.url, cand.via, verified=False, fetched_at=cand.via_fetched_at,
                                                         snippet=why, method="web search", source_type=sources.SECONDARY)
        row = m.CompanyFound(run_id=self.run.id, source=SOURCE, external_id=f"listed:{lead.row_id}"[:128], name=name, city=None,
                             domain=None, phone=None, extra=evidence, state=pipeline.State.SUCCEEDED)
        self.session.add(row)
        self.session.flush()
        self.session.add(m.CompanyEnrichment(company_id=row.id, city=None, website=None, business_type=self.brief.what))
        self.session.add(m.ResearchResult(company_id=row.id, run_id=self.run.id, status=verify.NEEDS_REVIEW))
        record = self.session.get(m.ResearchCandidate, lead.row_id)
        record.name, record.company_id, record.stage, record.status, record.drop_reason = name, row.id, "review", "saved", None
        self.session.commit()
        self.index.add(row.id, name, None, None, None, None, None)
        self.saved += 1
        lead.entry |= {"outcome": "saved", "company_id": row.id, "name": name, "listed_only": True}
        lead.entry.pop("reason", None)
        self.record()
        return "saved"


# Runs whose owner pressed "Stop and use what's found". The agent is one process, so this is enough.
STOP_REQUESTS: set[int] = set()
RANKING_LABEL = "Published ranking"
LISTS_LABEL = "Lists and directories"
MAX_REFRESH = 200  # saved organisations read again in one "refresh" pass


@dataclass
class _Live:
    """Timing and reasons of the run in progress, for the card and the chat."""

    max_seconds: float
    started: float = field(default_factory=time.monotonic)
    first_row_at: float | None = None
    reason: str | None = None  # enough, time_limit, stopped
    offered: dict[str, int] = field(default_factory=dict)  # candidates each source has given so far
    failed: dict[str, str] = field(default_factory=dict)


def _why_nothing(search: Any, failures: list[tuple[str, Exception]], out: "_Organisations") -> str:
    """The reasons nothing was found, from what really happened: never a guess."""
    parts = []
    engines = search.sources() if search is not None and hasattr(search, "sources") else []
    bad = [f"{e['engine']} ({e['reason']})" for e in engines if e["state"] in ("skipped", "failing") and e["reason"]]
    if bad:
        parts.append("Search engines not answering: " + ", ".join(bad) + ".")
    reasons = top_reasons(out.session, out.run.id)
    total = sum(n for _, n in reasons)
    if total:
        listed = "; ".join(f"{n} {reason}" for reason, n in reasons[:3])
        parts.append(f"{total} websites were looked at and none could be confirmed: {listed}.")
    elif not failures:
        parts.append("The sources returned no results for this search.")
    return (" " + " ".join(parts)) if parts else ""


def top_reasons(session: Session, run_id: int) -> list[tuple[str, int]]:
    """Why candidates were dropped, most common first."""
    rows = session.execute(
        select(m.ResearchCandidate.drop_reason, func.count())
        .where(m.ResearchCandidate.run_id == run_id, m.ResearchCandidate.status == "dropped")
        .group_by(m.ResearchCandidate.drop_reason)
    ).all()
    return sorted(((r or "no reason recorded", n) for r, n in rows), key=lambda x: -x[1])


def reconcile(session: Session, run_id: int) -> dict[str, int]:
    """Adds up every candidate of the run. Raises if any is undecided or dropped without a reason, so a stage
    can never be marked Done while its numbers do not add up."""
    rows = list(session.scalars(select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run_id)))
    undecided = [r for r in rows if r.status == "found"]
    no_reason = [r for r in rows if r.status == "dropped" and not r.drop_reason]
    saved = sum(1 for r in rows if r.status == "saved")
    rows_saved = session.scalar(
        select(func.count()).select_from(m.ResearchResult).join(m.CompanyFound, m.CompanyFound.id == m.ResearchResult.company_id)
        .where(m.ResearchResult.run_id == run_id, m.ResearchResult.status != fit.Status.DUPLICATE.value)
    ) or 0
    dropped = sum(1 for r in rows if r.status == "dropped")
    problems = []
    if undecided:
        problems.append(f"{len(undecided)} candidates were never decided")
    if no_reason:
        problems.append(f"{len(no_reason)} were dropped without a reason")
    if saved != rows_saved:
        problems.append(f"{saved} candidates say saved but {rows_saved} organisations are stored")
    if len(rows) != saved + dropped + len(undecided):
        problems.append("candidates in and out do not add up")
    if problems:
        raise HandOffMismatch("Hand-off mismatch between stages: " + "; ".join(problems) + ".")
    return {"in": len(rows), "saved": saved, "dropped": dropped}


def _sources(
    settings: Settings, city: str | None, brief: SearchBrief, budget: Budget, search: Search | None, skip: int = 0,
    batches: int = 1,
) -> list[DiscoverySource]:
    """`skip` continues an earlier search: the result pages it already asked for are not asked for again."""
    web = settings.web
    if brief.websites:
        return [] if skip else [GivenWebsites()]
    found: list[DiscoverySource] = []
    if search and (city or brief.area or brief.world) and web.searxng_enabled and web.websites_enabled:
        asked = islice(queries(city, brief, batches), skip, None)
        found.append(SearchSource(search, asked, budget.spend, web.max_searches_per_run * max(1, batches), web.search_concurrency))
    return found


# Why a website was dropped when it may well work another time: it could not be opened, the run's limits cut it
# short, or the run was stopped while it was being checked. "Run Verify" tries these again.
RETRY_REASONS = (
    "website could not be opened", "the run's limit of websites to open", "website reading is switched off",
    "not finished:", "not looked at:",
)
# Passed Verify or never needed, but left out because the requested number was already reached.
RESERVE_REASONS = ("not needed: enough candidates", "kept in reserve")


def retry_rows(session: Session, run_id: int, mode: str) -> list[m.ResearchCandidate]:
    """The candidates a second pass takes up again, oldest first. "verify" retries the ones that could not be
    checked; "more" also takes the ones that were left in reserve."""
    reasons = RETRY_REASONS + (RESERVE_REASONS if mode == "more" else ())
    rows = session.scalars(
        select(m.ResearchCandidate)
        .where(m.ResearchCandidate.run_id == run_id, m.ResearchCandidate.status == "dropped",
               m.ResearchCandidate.url.is_not(None))
        .order_by(m.ResearchCandidate.id)
    )
    return [r for r in rows if (r.drop_reason or "").startswith(reasons)]


async def _discover_organisations(
    session: Session, run: m.ResearchRun, settings: Settings, city: str | None, redis: Redis, prefix: str,
    search: Search | None, fetcher: Fetcher, brief: SearchBrief, contact_model: Any = None,
    resume: dict[str, Any] | None = None,
) -> str | None:
    """Discover, Verify and Review over a search. With `resume` ({"mode": "verify" | "more", "limit": n}) the same
    steps run again on a run that already exists: its stuck candidates are checked once more, and for "more" the
    search carries on with the result pages it had not asked for yet."""
    mode = (resume or {}).get("mode")
    web = settings.web
    limit = web.count_for((resume or {}).get("limit") or brief.limit)
    batches = web.batches(limit)
    budget = Budget(session, settings, run, batches)
    done_before = int((run.report or {}).get("searches") or 0) if mode else 0
    sources = [] if mode == "verify" else _sources(settings, city, brief, budget, search, skip=done_before, batches=batches)
    if not sources and not mode:
        raise pipeline.TooManyFailures("This search needs web search, which is switched off. Nothing was made up.")

    out = _Organisations(session, run, settings, city, redis, prefix, fetcher, brief, limit, batches)
    out.search, out.spend = search, budget.spend
    failures: list[tuple[str, Exception]] = []
    gave = {source.label: 0 for source in sources}
    state = _Live(web.discover_max_seconds * batches)

    retry: list[_Lead] = []
    if mode:
        out.adopt()
        retry = [out.adopt_lead(row) for row in retry_rows(session, run.id, mode)][: MAX_CANDIDATES]
    out.phase(discover="running" if sources else "done", verify="pending" if not retry else "running")
    out.step("discover" if sources else "verify")
    wanted = min(limit * web.candidate_multiplier, MAX_CANDIDATES * batches)
    queue: asyncio.Queue = asyncio.Queue()
    for lead in retry:  # taken up again first: they are already known to be worth another look
        queue.put_nowait((lead.source, lead))

    # "Top", "best", "largest": a published ranking is looked for first. What it names is taken in its order, and
    # the web search only fills the places it leaves. With no ranking, the result says so and nothing is ranked.
    if brief.ranking and not mode and not brief.websites:
        can_look = bool(search) and web.searxng_enabled and web.websites_enabled and hasattr(fetcher, "read_page")
        found = await rankings.find(search, fetcher, brief, city, budget.spend, web.ranking_pages) if can_look else {
            "status": "none", "note": rankings.NO_RANKING, "criteria": rankings.CRITERIA, "looked_at": [], "word": brief.ranking}
        out.report["ranking"] = rankings.stored(found)
        out.record()
        for candidate in sorted(rankings.candidates(found), key=lambda c: c.rank or 0)[:limit]:
            state.offered[RANKING_LABEL] = state.offered.get(RANKING_LABEL, 0) + 1
            queue.put_nowait((RANKING_LABEL, candidate))

    stop = asyncio.Event()
    produced = asyncio.Event()  # every source has given all it will give
    ranked_first = asyncio.Event()  # the ranking's own entries have been taken before the search adds others
    accepted = busy = 0
    if queue.empty():
        ranked_first.set()

    async def produce(source: DiscoverySource) -> None:
        await ranked_first.wait()
        if stop.is_set():
            return
        try:
            async for candidate in source.candidates(brief, city, limit):
                if stop.is_set():
                    return
                state.offered[source.label] = state.offered.get(source.label, 0) + 1
                await queue.put((source.label, candidate))
        except (AdapterError, pipeline.BudgetExceeded) as exc:
            failures.append((source.label, exc))
            state.failed[source.label] = str(exc).rstrip(".")

    async def handle(label: str, candidate: Any) -> None:
        nonlocal accepted
        again = isinstance(candidate, _Lead)  # a candidate the run already held, taken up again
        if stop.is_set() or accepted >= wanted:
            # Enough candidates were taken, or the run was stopped. Recorded, never silently lost.
            if not again:
                out.skip(label, candidate, "not looked at: the run was stopped" if stop.is_set() and state.reason != "enough"
                         else "not needed: enough candidates were already taken")
            return  # one taken up again keeps the reason it already had
        accepted += 1  # its place is held while it is looked at
        if again:
            lead, more = candidate, []
            out.begin(lead)
        else:
            lead, more = await out.admit(label, candidate)
        for extra in more:  # organisations a list or directory page names: candidates like any other
            state.offered[LISTS_LABEL] = state.offered.get(LISTS_LABEL, 0) + 1
            queue.put_nowait((LISTS_LABEL, extra))
        if lead is None:
            accepted -= 1
            return
        state.first_row_at = state.first_row_at or time.monotonic()
        out.phase(verify="running")
        if run.stage == "discover":
            out.step("verify")  # the step the run is on: Discover goes on beside it
        before = out.saved
        outcome = await out.process(lead)
        if mode:
            counted = out.report.setdefault("pass", {})
            counted["checked"] = counted.get("checked", 0) + 1
            counted["passed"] = counted.get("passed", 0) + (outcome != "dropped")
        if outcome == "dropped":
            # A site that was dropped does not use up a place: the cap counts sites still being checked and
            # sites that passed, so unreachable or unsuitable sites never crowd out good ones further down.
            accepted -= 1
            return
        if outcome == "reserve":
            return
        gave[lead.source] = gave.get(lead.source, 0) + out.saved - before
        if out.saved >= limit:
            state.reason = state.reason or "enough"
            stop.set()  # as many as were asked for: stop looking

    async def work() -> None:
        nonlocal busy
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                if busy == 0:
                    ranked_first.set()  # nothing waiting and nothing being checked: the search may add its own
                    if produced.is_set():
                        return
                await asyncio.sleep(0.01)
                continue
            busy += 1
            try:
                await handle(*item)
            finally:
                busy -= 1

    async def finish_discovery(tasks: list[asyncio.Task]) -> None:
        await asyncio.gather(*tasks, return_exceptions=True)
        out.phase(discover="done")
        produced.set()

    async def watch() -> None:
        while not stop.is_set():
            await asyncio.sleep(0.25)
            if run.id in STOP_REQUESTS:
                state.reason = "stopped"
                stop.set()
            elif time.monotonic() - state.started > state.max_seconds:
                state.reason = "time_limit"
                stop.set()
            out.live(state, search, sources, failures)

    producers = [asyncio.create_task(produce(source)) for source in sources]
    finisher = asyncio.create_task(finish_discovery(producers))
    workers = [asyncio.create_task(work()) for _ in range(max(1, web.verify_workers))]
    watcher = asyncio.create_task(watch())
    everyone = asyncio.gather(*workers)
    stopped = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait({everyone, stopped}, return_when=asyncio.FIRST_COMPLETED)
        if not everyone.done():
            for task in producers:
                task.cancel()
            try:  # organisations already being verified get a short grace to finish
                await asyncio.wait_for(asyncio.shield(everyone), web.verify_grace_seconds)
            except TimeoutError:
                pass
        if everyone.done() and not everyone.cancelled() and everyone.exception() is not None:
            raise everyone.exception()  # a real failure in a worker is the run's failure, not a quiet gap
    finally:
        stop.set()
        for task in (watcher, stopped, finisher, *producers, *workers):
            task.cancel()
        await asyncio.gather(watcher, stopped, finisher, *producers, *workers, return_exceptions=True)
        STOP_REQUESTS.discard(run.id)
    leftover = {
        "time_limit": "not looked at: the time limit was reached",
        "stopped": "not looked at: the run was stopped",
    }.get(state.reason or "", "not needed: enough candidates were already taken")
    while not queue.empty():
        item = queue.get_nowait()
        if not isinstance(item[1], _Lead):  # one taken up again keeps its earlier reason
            out.skip(item[0], item[1], leftover)
    if state.reason:  # stopped, out of time or enough: whatever was mid-check is dropped, with that reason
        out.resolve_unfinished(leftover.replace("looked at", "finished").replace("not needed", "not finished"))
    reconcile(session, run.id)  # in = saved + dropped, every drop has a reason, or the run fails here
    out.phase(discover="done", verify="done")
    out.live(state, search, sources, failures)
    out.step("dedupe")
    await out.enrich_with_model(contact_model)

    out.step("prepare")
    notes = [f"{label} was unavailable: {str(exc).rstrip('.')}." for label, exc in failures]
    await pipeline.audit(redis, prefix, "web_search_finished", run_id=run.id, city=city, saved=out.saved)
    out.report["searches"] = done_before + sum(getattr(source, "asked", 0) for source in sources)
    out.record()
    if sources and not out.saved and len(failures) == len(sources):
        if len(failures) == 1 and isinstance(failures[0][1], QuotaExhausted | pipeline.BudgetExceeded):
            raise failures[0][1]
        raise pipeline.TooManyFailures(" ".join([*notes, "Nothing was made up to fill the gap."]))

    where = " worldwide" if brief.world else f" in {city or brief.area}" if (city or brief.area) else " on those websites"
    if state.reason == "time_limit":
        notes.insert(0, f"Stopped after {state.max_seconds:g} s, the time limit for finding organisations. What was found is kept.")
    elif state.reason == "stopped":
        notes.insert(0, "Stopped at your request. What was found is kept.")
    if not out.saved:
        why = _why_nothing(search, failures, out)
        notes.insert(0, f"No new organisations matching '{brief.what}' could be confirmed{where}.{why}")
    elif brief.limit and out.saved < limit:
        notes.insert(0, f"Found {out.saved} of the {limit} asked for. Web search may not list every one.")
    if brief.asked and brief.asked > limit:
        notes.append(f"You asked for {brief.asked}. One run holds at most {web.max_per_run}: the rest can follow in another run.")
    failed = {label for label, _ in failures}
    if len([label for label, n in gave.items() if n]) > 1:
        counts = ", ".join(f"{label} {n}" for label, n in gave.items() if label not in failed and n)
        if counts:
            notes.append(f"New results by source: {counts}.")
    if out.unopened:
        more = f" and {len(out.unopened) - 5} more" if len(out.unopened) > 5 else ""
        notes.append(
            f"Could not open, so nothing was saved from them (unverified): {', '.join(out.unopened[:5])}{more}."
        )
    return " ".join(notes) or None


async def execute_web_run(
    engine: Engine, run_id: int, settings: Settings, city: str | None, redis: Redis,
    search: Search, fetcher: Fetcher, extractor: Any = None, prefix: str = "cargoflow",
    brief: SearchBrief | None = None, contact_model: Any = None,
) -> None:
    """`extractor` is no longer used (nothing is read by a model here); it stays so older callers keep working."""
    with Session(engine) as session:
        run = session.get_one(m.ResearchRun, run_id)
        status, alert = "completed", None
        try:
            if run.adapter_mode != "web":
                raise RuntimeError("a web run needs adapter_mode 'web'")
            await pipeline.audit(
                redis, prefix, "run_started", run_id=run_id, trigger=run.trigger, city=city,
                searched_for=brief.what if brief else None,
            )
            if brief is None:
                raise pipeline.TooManyFailures("A search needs to say what to look for. Nothing was searched.")
            alert = await _discover_organisations(
                session, run, settings, city, redis, prefix, search, fetcher, brief, contact_model
            )
        except (QuotaExhausted, pipeline.BudgetExceeded) as exc:
            session.rollback()
            status, alert = "budget_stopped", str(exc)
        except (ProviderAccessError, pipeline.TooManyFailures, HandOffMismatch) as exc:
            session.rollback()
            status, alert = "failed", str(exc)
        except Exception as exc:
            session.rollback()
            status, alert = "failed", f"{type(exc).__name__}: {str(exc)[:200]}. See the research-agent logs."
            log.exception("web research run failed", extra={"run_id": run_id})

        try:
            # Nothing is sent to Outreach here. A person approves each result first (see handoff.py).
            await pipeline.audit(redis, prefix, "run_finished", run_id=run_id, status=status)
        except Exception:
            session.rollback()
            status, alert = "failed", "The audit log could not be written. See the logs."
            log.exception("could not write the audit log", extra={"run_id": run_id})
        run.status, run.alert, run.finished_at = status, alert, utcnow()
        session.flush()
        # Verify and Review are over: the run now waits for a person (or says why nothing is waiting).
        gate.finish_collection(session, run)
        session.commit()
        await chatlog.announce(session, run)  # what the run produced, in the chat it was asked from


async def recheck(engine: Engine, redis: Redis, prefix: str, fetcher: Fetcher, company_ids: list[int]) -> dict[int, str]:
    """Reads again the organisations whose stored result is too old to send as it is. {company_id: why it could not
    be confirmed again}: those are not sent, and the reason is shown."""
    with Session(engine) as session:
        counts = await _refresh_known(session, None, redis, prefix, fetcher, company_ids)
        session.commit()
    return {i: "Its stored details are older than the re-check age and its website could not be read again to confirm them."
            for i in counts["failed_ids"]}


def _merged_contacts(old: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    """The stored evidence with the contact fields the website shows today. A field the site no longer shows is kept
    as it was: fresh details replace old ones, they never blank them."""
    fields = dict(old.get("fields") or {})
    for name in ("email", "phone", "address"):
        found = (fresh.get("fields") or {}).get(name)
        if found and found.get("value"):
            fields[name] = found
    merged = {**old, "fields": fields, "checked_at": fresh.get("checked_at") or old.get("checked_at")}
    now = fresh.get("contacts") or {}
    if now.get("emails") or now.get("phones"):
        merged["contacts"] = {**(old.get("contacts") or {}), **{k: now[k] for k in ("emails", "phones") if now.get(k)}}
    return merged


async def _refresh_known(
    session: Session, run: m.ResearchRun | None, redis: Redis, prefix: str, fetcher: Fetcher, company_ids: list[int],
) -> dict[str, Any]:
    """Reads the websites of organisations that are already saved again, straight from the website (not the cache),
    and updates their stored contact details. Nothing is sent anywhere: sending stays a separate, approved step."""
    read = getattr(fetcher, "read_site_fresh", None) or fetcher.read_site
    counts: dict[str, Any] = {"checked": 0, "changed": 0, "failed": 0, "failed_ids": []}
    for company_id in dict.fromkeys(company_ids[:MAX_REFRESH]):
        company = session.get(m.CompanyFound, company_id)
        if company is None or company.source != "web" or not company.domain:
            continue
        counts["checked"] += 1
        counts["failed_ids"].append(company_id)  # taken off again once it has been read and confirmed
        earlier = session.get(m.ResearchRun, company.run_id)
        query = dict((earlier.query or {}) if earlier else {})
        try:
            brief = SearchBrief(**{k: query[k] for k in BRIEF_KEYS if query.get(k)})
        except Exception:
            counts["failed"] += 1
            continue
        evidence = company.extra or {}
        url = ((evidence.get("fields") or {}).get("website") or {}).get("value") or f"https://{company.domain}/"
        try:
            site = await read(url)
        except FetchError:
            counts["failed"] += 1
            continue
        found, _ = general.diagnose(site, brief, query.get("city"))
        if found is None:
            counts["failed"] += 1
            continue
        found = await _without_suppressed_contacts(redis, prefix, found)
        before = review.contacts(session, company)
        company.extra = _merged_contacts(evidence, found.evidence(query.get("city")))
        after = review.contacts(session, company)
        if after[1]:
            company.phone = after[1][:32]
        counts["changed"] += before != after
        counts["failed_ids"].remove(company_id)
        session.commit()
    return counts


async def execute_pass(
    engine: Engine, run_id: int, settings: Settings, city: str | None, redis: Redis,
    search: Search | None, fetcher: Fetcher, prefix: str = "cargoflow", brief: SearchBrief | None = None,
    resume: dict[str, Any] | None = None, contact_model: Any = None,
) -> None:
    """A second pass over a run that already exists, asked for in the chat:

    "verify"  checks again the websites that could not be checked (Verify, on the run the owner is looking at);
    "more"    the same, plus the candidates left in reserve, and then the result pages not asked for yet, until the
              raised count is reached;
    "fresh"   reads the websites of organisations that are already saved again and updates their contact details.

    What the run already holds is kept: a pass that fails leaves the earlier results as they were."""
    mode = (resume or {}).get("mode")
    with Session(engine) as session:
        run = session.get_one(m.ResearchRun, run_id)
        was = dict(((run.report or {}).get("pass") or {}).get("was") or {})
        note, error = None, None
        try:
            await pipeline.audit(redis, prefix, "pass_started", run_id=run_id, mode=mode)
            if mode == "fresh":
                counts = await _refresh_known(session, run, redis, prefix, fetcher, list((resume or {}).get("company_ids") or []))
                report = dict(run.report or {})
                report["pass"] = {**(report.get("pass") or {}), **counts}
                if not modelstate.unavailable():  # read again with the model: the run no longer needs it
                    report.pop("model", None)
                run.report = report
            elif brief is None:
                raise RuntimeError("a pass over a search needs the search's brief")
            else:
                note = await _discover_organisations(
                    session, run, settings, city, redis, prefix, search, fetcher, brief, contact_model, resume=resume
                )
        except (QuotaExhausted, pipeline.BudgetExceeded, ProviderAccessError, pipeline.TooManyFailures, HandOffMismatch) as exc:
            session.rollback()
            error = str(exc)
        except Exception as exc:
            session.rollback()
            error = f"{type(exc).__name__}: {str(exc)[:200]}. See the research-agent logs."
            log.exception("second pass failed", extra={"run_id": run_id})
        if error:  # whatever was being checked when it failed can be tried again
            session.execute(
                m.ResearchCandidate.__table__.update()
                .where(m.ResearchCandidate.run_id == run_id, m.ResearchCandidate.status == "found")
                .values(stage="verify", status="dropped", drop_reason="not finished: the pass did not complete")
            )
        run = session.get_one(m.ResearchRun, run_id)
        report = dict(run.report or {})
        info = {**(report.get("pass") or {}), "mode": mode, "finished": True, "error": error}
        report["pass"] = info
        report["phase"] = {"discover": "done", "verify": "done"}
        run.report = report
        run.status = "completed"
        run.alert = was.get("alert") if error else None
        run.finished_at = utcnow()
        gate.finish_pass(session, run)
        session.commit()
        try:
            await pipeline.audit(redis, prefix, "pass_finished", run_id=run_id, mode=mode, ok=error is None)
        except Exception:
            log.exception("could not write the audit log", extra={"run_id": run_id})
        await chatlog.announce(session, run, mode)
