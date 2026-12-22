"""One real-time research run: find websites, read them, verify, dedupe, save.

Nothing from the search engine is stored. Without a brief this is the logistics search: a row is
written only for a company whose name, city, business type and a contact detail were all confirmed
on its own website. With a brief (any kind of organisation) a company whose name and website are
confirmed but which is missing a proof is also saved, as "Needs review", and is never published.
"""
import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Protocol

from redis.asyncio import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cargoflow_shared.adapters import AdapterError
from cargoflow_shared.db import utcnow

from app import models as m
from app.adapters import Contact, ProviderAccessError, QuotaExhausted
from app.adapters.web.extract import Claim
from app.adapters.web.fetch import FetchError, Site, domain_of
from app.adapters.web.osm import AREA_RADIUS_KM, ATTRIBUTION, OpenStreetMap, Place
from app.adapters.web.wikidata import WikidataPlaces, classes_for
from app.adapters.web.sources import Candidate, DiscoverySource, GivenWebsites, MapSource, SearchSource
from app.config import SERVICE_NAME, Settings
from app.brief import SearchBrief
from app.services import contacts, dedupe, fit, general, model_contacts, pipeline, privacy, verify

log = logging.getLogger(__name__)
timing = logging.getLogger("timing")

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
WEBSITES_AT_ONCE = 6
# A hard ceiling. WEB_MAX_COMPANIES_PER_RUN can lower it but not raise it.
MAX_COMPANIES_PER_RUN = 10
# A search for a chosen kind of organisation may ask for more: the map answers many in one request.
MAX_ORGANISATIONS_PER_RUN = 50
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


def queries(city: str, brief: SearchBrief | None = None) -> Iterator[tuple[str, int]]:
    # Page by page across all business types, so a small run is not all freight forwarders.
    templates = general.queries(brief, city) if brief else [t.format(city=city) for t in QUERIES]
    for page in range(RESULT_PAGES):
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
    company: verify.Company,
) -> bool:
    """Saves the company and its result in one transaction. Returns False if it was a duplicate."""
    saved_city = city if company.city_source else None
    phone = company.phones[0][0] if company.phones else None
    address = company.evidence(city)["fields"]["address"]["value"]
    match = index.find(company.name, saved_city, site.domain, None, phone, address)
    row = m.CompanyFound(
        run_id=run.id, source=SOURCE, external_id=site.domain[:128], name=company.name, city=saved_city,
        domain=site.domain, phone=phone,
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
        index.add(row.id, company.name, saved_city, site.domain, None, phone, address)
    return not match


def _listed(value: str | None, source: str) -> dict:
    """What a public listing says: shown with where it came from, and never as verified."""
    if not value:
        return {"status": verify.NOT_FOUND, "value": None, "source_url": None}
    return {"status": verify.UNVERIFIED, "value": value, "source_url": source}


def _same(kind: str, ours: str, theirs: str) -> bool:
    if kind == "phone":
        return dedupe.normalize_phone(ours) == dedupe.normalize_phone(theirs)
    if kind == "website":
        return domain_of(ours) == domain_of(theirs)
    a, b = verify.words(ours), verify.words(theirs)
    return a == b if kind == "email" else a in b or b in a


def _map_evidence(place: Place, brief: SearchBrief, city: str, company: verify.Company | None) -> dict:
    listing = {
        "company_name": place.name,
        # Volunteers sometimes type an email address into the website tag.
        "website": None if "@" in (place.website or "") else place.website,
        "location": city,
        "address": place.address,
        "business_type": brief.what,
        "email": place.email.lower() if place.email and fit.is_business_email(place.email) else None,
        "phone": place.phone,
    }
    if company:
        evidence = company.evidence(city)
        fields = evidence["fields"]
        # A page title is a poor name; the listing's is kept when the two differ.
        if not _same("company_name", fields["company_name"]["value"], place.name):
            fields["company_name"] = _listed(place.name, place.url)
        for key, value in listing.items():
            if not value or key in ("business_type", "location"):
                continue
            if fields[key]["status"] == verify.NOT_FOUND:
                fields[key] = _listed(value, place.url)
            elif _same(key, fields[key]["value"], value):
                fields[key]["also_listed_in"] = place.url
    else:
        evidence = {
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "searched_city": city,
            "searched_for": brief.what,
            "fields": {key: _listed(value, place.url) for key, value in listing.items()},
        }
        evidence["fields"]["business_type"]["quote"] = (
            "Listed as this kind on Wikidata" if place.origin == "wikidata" else f"OpenStreetMap tag {place.tag}"
        )
    return evidence | {
        "origin": place.origin,
        "attribution": "Wikidata (CC0)" if place.origin == "wikidata" else ATTRIBUTION,
        "listing_url": place.url,
        "distance_km": place.distance_km,
        "coordinates": {"lat": place.lat, "lon": place.lon},
        "searched_area": brief.area,
    }


async def _drop_suppressed_fields(redis: Redis, prefix: str, fields: dict) -> None:
    for key in ("email", "phone"):
        value = fields[key]["value"]
        if value and not await privacy.without_suppressed(redis, prefix, [Contact("", "", **{key: value})]):
            fields[key] = _listed(None, "")


def _save_place(
    session: Session, run: m.ResearchRun, index: dedupe.DedupeIndex, city: str, brief: SearchBrief, place: Place,
    domain: str | None, company: verify.Company | None, evidence: dict,
) -> bool:
    fields = evidence["fields"]
    name = place.name[:255]
    phone = (fields["phone"]["value"] or "")[:32] or None
    address = fields["address"]["value"]
    match = index.find(name, city, domain, None, phone, address)
    row = m.CompanyFound(
        run_id=run.id, source=SOURCE, external_id=place.external_id, name=name, city=city, domain=domain,
        phone=phone, extra=evidence, state=None if match else pipeline.State.SUCCEEDED,
    )
    session.add(row)
    session.flush()
    if match:
        session.add(m.DuplicateMatch(company_id=row.id, matched_company_id=match.company_id, matched_on=match.matched_on))
        status = fit.Status.DUPLICATE.value
    else:
        website = (fields["website"]["value"] or "")[:255] or None
        session.add(m.CompanyEnrichment(company_id=row.id, city=city, website=website, business_type=brief.what))
        status = company.status() if company else verify.NEEDS_REVIEW
    session.add(m.ResearchResult(company_id=row.id, run_id=run.id, status=status))
    session.commit()
    if not match:
        index.add(row.id, name, city, domain, None, phone, address)
    return not match


def _known(evidence: dict, require: list[str]) -> bool:
    return all(evidence["fields"][name]["value"] for name in require)


def _abroad(place: Place) -> bool:
    phone = (place.phone or "").strip()
    host = (domain_of(place.website if "://" in place.website else f"https://{place.website}") or "") if place.website else ""
    return (phone.startswith("+") and not phone.startswith("+91")) or host.endswith((".pk", ".bd", ".lk", ".np", ".cn"))


# The steps of a search for a chosen kind of organisation, in the order they run.
STEPS = ("discover", "websites", "verify", "dedupe", "prepare")
# Candidates gathered for each organisation wanted: some turn out unreadable, something else or already known.
CANDIDATES_PER_ORGANISATION = 3
MAX_CANDIDATES = 150
MODEL_BATCH = 12  # organisations in the one batched contact-extraction call


@dataclass
class _Lead:
    """One candidate as it moves through the steps."""

    source: str
    url: str | None
    domain: str | None  # the organisation's own, or None
    place: Place | None = None
    site: Site | None = None
    not_opened: bool = False
    tried: bool = False  # its website was actually requested (not switched off, not over the run's limit)
    company: verify.Company | None = None
    evidence: dict | None = None
    entry: dict = field(default_factory=dict)  # its line in the run's report


class _Organisations:
    """Turns candidates from any source into saved results, the same way for every kind of organisation.

    Each step is finished for every candidate before the next one starts.
    """

    def __init__(
        self, session: Session, run: m.ResearchRun, settings: Settings, city: str | None, redis: Redis,
        prefix: str, fetcher: Fetcher, brief: SearchBrief, limit: int,
    ) -> None:
        self.session, self.run, self.web, self.city = session, run, settings.web, city
        self.redis, self.prefix, self.fetcher, self.brief, self.limit = redis, prefix, fetcher, brief, limit
        self.index = pipeline.load_index(session, run.adapter_mode)
        self.seen: set[str] = set()
        self.saved = self.sites_read = 0
        self.stage_name, self.stage_started = None, 0.0
        self.unopened: list[str] = []  # searched websites that could not be read
        # What became of everything found, for the page. Names, addresses of pages and outcomes: no contacts.
        self.report: dict[str, Any] = {"found": [], "known": []}
        self._blocked = tuple(d.lower() for d in self.web.blocked_domains)
        self.leads: list[_Lead] = []
        self.search: Any = None  # set by the run: used for the "site:domain contact" search
        self.spend: Any = None

    def record(self) -> None:
        self.run.report = json.loads(json.dumps(self.report))
        self.session.commit()

    def blocked(self, domain: str | None) -> bool:
        """A directory, news, social, Q&A or aggregator site, by the configured list. Decided in code."""
        return bool(domain) and any(domain == d or domain.endswith("." + d) for d in self._blocked)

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
        """The website, or None if it cannot or may not be read."""
        if not self.web.websites_enabled or self.sites_read >= self.web.max_sites_per_run:
            return None
        self.sites_read += 1
        lead.tried = True
        try:
            return await self.fetcher.read_site(url)
        except FetchError:
            return None

    # --- step 1 ---

    def candidate(self, source: str, candidate: Candidate) -> _Lead | None:
        """None for what is abroad, excluded, already known or not an organisation's own website."""
        place = candidate.place
        if not place:
            domain = domain_of(candidate.url or "")
            if not verify.is_company_domain(domain, any_organisation=True) or self.blocked(domain):
                return None
            if domain in self.index.domains:
                self._known_already(domain, candidate.url, "Saved by an earlier search (same website)")
                return None
            if domain in self.seen:
                return None  # the search engine lists one website many times
            self.seen.add(domain)
            return self._lead(_Lead(source, candidate.url, domain), None, candidate.url)

        if _abroad(place):  # India only: a mapping slip can put a foreign business here
            return None
        known = select(m.CompanyFound.id).where(m.CompanyFound.external_id == place.external_id).limit(1)
        if any(verify._contains(place.name, w) for w in self.brief.exclude):
            return None
        if self.session.scalar(known):
            self._known_already(place.name, place.url, "Saved by an earlier search (same listing)")
            return None
        url = None if "@" in (place.website or "") else place.website
        if url and "://" not in url:
            url = f"https://{url}"
        domain = domain_of(url) if url else None
        if domain and (not verify.is_company_domain(domain, any_organisation=True) or self.blocked(domain)):
            domain = None  # a social or listing page is not the organisation's own website
        if domain:
            if domain in self.index.domains:
                self._known_already(place.name, place.url, "Saved by an earlier search (same website)")
                return None
            if domain in self.seen:
                self._known_already(place.name, place.url, "Same website as another one in this search")
                return None
            self.seen.add(domain)
        return self._lead(_Lead(source, url, domain, place), place.name, place.url)

    # --- step 2 ---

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
        if lead.place:
            # A blocked or missing website leaves the listing, shown as not confirmed.
            lead.not_opened = site is None
            if site and site.domain == lead.domain:
                lead.site = site
            return
        if site is None:
            if lead.tried:  # tried, rather than switched off or over the limit
                self.unopened.append(lead.url)
            return
        if site.domain != lead.domain:  # redirected somewhere else
            if not verify.is_company_domain(site.domain, any_organisation=True):
                return
            if site.domain in self.seen or site.domain in self.index.domains:
                return
            self.seen.add(site.domain)
            lead.domain = site.domain
        lead.site = site

    async def contact_search(self, lead: _Lead) -> None:
        """The site shows no contact: one more search for that domain's contact page, then read what it finds.
        Only pages on the organisation's own domain are read, and robots.txt is obeyed."""
        if not (lead.site and self.search is not None and self.spend is not None):
            return
        if any(contacts.collect(lead.site)):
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
        found = await model_contacts.extract_batch(provider, [lead.site for lead, _ in todo][:MODEL_BATCH])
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
                    fields[name] = {"status": verify.VERIFIED, "value": top.value, "source_url": top.source_url,
                                    "method": top.method, "snippet": top.snippet}
            evidence["fields"] = fields
            evidence["contacts"] = {"emails": [h.evidence() for h in emails], "phones": [h.evidence() for h in phones]}
            row.extra = evidence
            if phones:
                row.phone = phones[0].value[:32]
            lead.entry["contact_method"] = "model"
            self.session.commit()

    # --- step 3 ---

    async def check(self, lead: _Lead) -> bool:
        """Checks the details and contacts. False if there is nothing that may be saved."""
        kept = await self._check(lead)
        if lead.company:
            lead.entry["name"] = lead.entry["name"] or lead.company.name
        lead.entry["outcome"] = "checked" if kept else "not_confirmed"
        return kept

    async def _check(self, lead: _Lead) -> bool:
        if lead.site and lead.place and general.is_listing_site(lead.site):
            # The listing stays, without a directory as its website.
            lead.place, lead.domain, lead.site = replace(lead.place, website=None), None, None
        if lead.site:
            lead.company = general.check(lead.site, self.brief, self.city)
        # No map vouches for a searched website, so one that only mentions the kind is not saved.
        if not lead.place and not (lead.company and lead.company.type_verified):
            return False
        if lead.company:
            lead.company = await _without_suppressed_contacts(self.redis, self.prefix, lead.company)
        if lead.place:
            lead.evidence = _map_evidence(lead.place, self.brief, self.city, lead.company)
            if lead.not_opened:
                lead.evidence["website_not_opened"] = True
            await _drop_suppressed_fields(self.redis, self.prefix, lead.evidence["fields"])
        else:
            lead.evidence = lead.company.evidence(self.city)
        return _known(lead.evidence, self.brief.require)

    # --- step 4 ---

    def save(self, lead: _Lead) -> None:
        """Saves one organisation, marked as a duplicate if it is already known."""
        if not lead.place:
            new = _save(self.session, self.run, self.index, self.city, lead.site, lead.company)
        elif self._corroborate(lead.place):
            lead.entry["outcome"] = "merged"  # one organisation from two sources: one record, both links
            return
        else:
            new = _save_place(
                self.session, self.run, self.index, self.city, self.brief, lead.place, lead.domain,
                lead.company, lead.evidence,
            )
        self.saved += new
        row = self.session.scalar(
            select(m.CompanyFound).where(m.CompanyFound.run_id == self.run.id).order_by(m.CompanyFound.id.desc()).limit(1)
        )
        lead.entry |= {"outcome": "saved" if new else "duplicate", "company_id": row.id}
        if not new:
            match = self.session.scalar(select(m.DuplicateMatch).where(m.DuplicateMatch.company_id == row.id))
            other = self.session.get(m.CompanyFound, match.matched_company_id)
            lead.entry |= {"matched_name": other.name, "matched_on": match.matched_on}

    def _corroborate(self, place: Place) -> bool:
        """Another source naming what this run already saved adds its link, not a second row."""
        for row in self.session.scalars(select(m.CompanyFound).where(m.CompanyFound.run_id == self.run.id)):
            evidence = row.extra or {}
            if verify.words(row.name) != verify.words(place.name) or evidence.get("origin") in (None, place.origin):
                continue
            field = dict(evidence["fields"]["company_name"])
            field.setdefault("also_listed_in", place.url)
            row.extra = evidence | {"fields": evidence["fields"] | {"company_name": field}}
            self.session.commit()
            return True
        return False


# Runs whose owner pressed "Stop and use what's found". The agent is one process, so this is enough.
STOP_REQUESTS: set[int] = set()
_DONE = object()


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
    if out.report["found"] and not out.saved:
        parts.append(f"{len(out.report['found'])} websites were checked and none could be confirmed as the kind asked for.")
    elif not out.report["found"] and not failures:
        parts.append("The sources returned no results for this search.")
    return (" " + " ".join(parts)) if parts else ""


def _sources(
    settings: Settings, city: str | None, brief: SearchBrief, budget: Budget,
    search: Search | None, places: OpenStreetMap | None, wikidata: WikidataPlaces | None = None,
) -> list[DiscoverySource]:
    web = settings.web
    if brief.websites:
        return [GivenWebsites()]
    found: list[DiscoverySource] = []
    if places and city:
        found.append(MapSource(places, general.terms(brief.what), budget.spend))
    if wikidata and city and classes_for(general.terms(brief.what)):
        found.append(MapSource(wikidata, general.terms(brief.what), budget.spend, "wikidata"))
    # A web search cannot show how far away something is, so it must not answer a distance search.
    if search and city and web.searxng_enabled and web.websites_enabled and not brief.radius_km:
        found.append(SearchSource(search, queries(city, brief), budget.spend, web.max_searches_per_run, web.search_concurrency))
    return found


async def _discover_organisations(
    session: Session, run: m.ResearchRun, settings: Settings, city: str | None, redis: Redis, prefix: str,
    search: Search | None, fetcher: Fetcher, brief: SearchBrief, places: OpenStreetMap | None,
    wikidata: WikidataPlaces | None = None, contact_model: Any = None,
) -> str | None:
    limit = min(brief.limit or settings.web.max_companies_per_run, MAX_ORGANISATIONS_PER_RUN)
    budget = Budget(session, settings, run)
    sources = _sources(settings, city, brief, budget, search, places, wikidata)
    if not sources:
        need = "OpenStreetMap" if brief.radius_km else "OpenStreetMap or web search"
        raise pipeline.TooManyFailures(f"This search needs {need}, which is switched off. Nothing was made up.")

    out = _Organisations(session, run, settings, city, redis, prefix, fetcher, brief, limit)
    out.search, out.spend = search, budget.spend
    web = settings.web
    failures: list[tuple[str, Exception]] = []
    gave = {source.label: 0 for source in sources}
    state = _Live(web.discover_max_seconds)

    out.phase(discover="running", verify="pending")
    out.step("discover")
    wanted = min(limit * web.candidate_multiplier, MAX_CANDIDATES)
    queue: asyncio.Queue = asyncio.Queue()
    stop = asyncio.Event()
    accepted = 0

    async def produce(source: DiscoverySource) -> None:
        try:
            async for candidate in source.candidates(brief, city, limit):
                if stop.is_set():
                    return
                state.offered[source.label] = state.offered.get(source.label, 0) + 1
                await queue.put((source.label, candidate))
        except (AdapterError, pipeline.BudgetExceeded) as exc:
            failures.append((source.label, exc))
            state.failed[source.label] = str(exc).rstrip(".")

    async def work() -> None:
        nonlocal accepted
        while True:
            item = await queue.get()
            if item is _DONE:
                queue.put_nowait(_DONE)  # the next worker must see it too
                return
            if stop.is_set() or accepted >= wanted:
                continue  # enough candidates were taken; what is left is not looked at
            label, candidate = item
            lead = out.candidate(label, candidate)
            if lead is None:
                continue
            accepted += 1
            state.first_row_at = state.first_row_at or time.monotonic()
            out.phase(verify="running")
            if run.stage == "discover":
                out.step("verify")  # the step the run is on: Discover goes on beside it
            await out.open_website(lead)
            kept = await out.check(lead)
            if lead.company and lead.company.type_verified and not (lead.company.emails or lead.company.phones):
                await out.contact_search(lead)
                if lead.entry.get("contact_search"):
                    kept = await out.check(lead)
            if not kept:
                continue
            if out.saved >= limit:
                lead.entry["outcome"] = "over_limit"
                continue
            before = out.saved
            out.save(lead)
            gave[lead.source] += out.saved - before
            out.record()
            if out.saved >= limit:
                state.reason = state.reason or "enough"
                stop.set()  # as many as were asked for: stop looking

    async def finish_discovery(tasks: list[asyncio.Task]) -> None:
        await asyncio.gather(*tasks, return_exceptions=True)
        out.phase(discover="done")
        queue.put_nowait(_DONE)

    async def watch() -> None:
        while not stop.is_set():
            await asyncio.sleep(0.25)
            if run.id in STOP_REQUESTS:
                state.reason = "stopped"
                stop.set()
            elif time.monotonic() - state.started > web.discover_max_seconds:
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
    out.phase(discover="done", verify="done")
    out.live(state, search, sources, failures)
    out.step("dedupe")
    await out.enrich_with_model(contact_model)

    out.step("prepare")
    notes = [f"{label} was unavailable: {str(exc).rstrip('.')}." for label, exc in failures]
    await pipeline.audit(redis, prefix, "web_search_finished", run_id=run.id, city=city, saved=out.saved)
    if not out.saved and len(failures) == len(sources):
        if len(failures) == 1 and isinstance(failures[0][1], QuotaExhausted | pipeline.BudgetExceeded):
            raise failures[0][1]
        raise pipeline.TooManyFailures(" ".join([*notes, "Nothing was made up to fill the gap."]))

    where = f" in {city}" if city else " on those websites"
    if state.reason == "time_limit":
        notes.insert(0, f"Stopped after {web.discover_max_seconds:g} s, the time limit for finding organisations. What was found is kept.")
    elif state.reason == "stopped":
        notes.insert(0, "Stopped at your request. What was found is kept.")
    if not out.saved:
        why = _why_nothing(search, failures, out)
        notes.insert(0, f"No new organisations matching '{brief.what}' could be confirmed{where}.{why}")
    elif brief.limit and out.saved < limit:
        notes.insert(0, f"Found {out.saved} of the {limit} asked for. The free sources may not list every one.")
    elif places and not brief.limit:
        notes.insert(0, f"Saved {out.saved} (at most {limit} a run). The free sources may not list every one.")
    failed = {label for label, _ in failures}
    if len(sources) > 1:
        counts = ", ".join(f"{label} {n}" for label, n in gave.items() if label not in failed)
        if counts:
            notes.append(f"New results by source: {counts}.")
    if out.unopened:
        more = f" and {len(out.unopened) - 5} more" if len(out.unopened) > 5 else ""
        notes.append(
            f"Could not open, so nothing was saved from them (unverified): {', '.join(out.unopened[:5])}{more}."
        )
    if places and brief.area and not brief.radius_km and out.saved < limit:
        notes.append(f"Looked within {AREA_RADIUS_KM:g} km of {brief.area}. Ask for 'within 5 km' to widen.")
    return " ".join(notes) or None


async def _discover(
    session: Session, run: m.ResearchRun, settings: Settings, city: str, redis: Redis, prefix: str,
    search: Search, fetcher: Fetcher, extractor: Extractor,
) -> str | None:
    """The logistics search of the "Run research now" button. A message for the user, or None."""
    budget = Budget(session, settings, run)
    index = pipeline.load_index(session, run.adapter_mode)
    seen: set[str] = set()
    saved = 0
    sites_read = 0
    max_companies = min(settings.web.max_companies_per_run, MAX_COMPANIES_PER_RUN)
    search_failures = 0
    ai_failures = 0

    async def batches() -> AsyncIterator[list[str]]:
        nonlocal search_failures
        for number, (query, page) in enumerate(queries(city)):
            if saved >= max_companies or number >= settings.web.max_searches_per_run:
                return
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
            yield urls

    async for urls in batches():
        for url in urls:
            if saved >= max_companies:
                break
            domain = domain_of(url)
            if not verify.is_company_domain(domain, any_organisation=False) or domain in seen or domain in index.domains:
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
                if not verify.is_company_domain(site.domain, any_organisation=False) or site.domain in seen or site.domain in index.domains:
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
    engine: Engine, run_id: int, settings: Settings, city: str | None, redis: Redis,
    search: Search, fetcher: Fetcher, extractor: Extractor, prefix: str = "cargoflow",
    brief: SearchBrief | None = None, places: OpenStreetMap | None = None,
    wikidata: WikidataPlaces | None = None, contact_model: Any = None,
) -> None:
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
            if brief:
                alert = await _discover_organisations(
                    session, run, settings, city, redis, prefix, search, fetcher, brief, places, wikidata, contact_model
                )
            else:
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
            # Nothing is sent to Outreach here. A person approves each result first (see handoff.py).
            await pipeline.audit(redis, prefix, "run_finished", run_id=run_id, status=status)
        except Exception:
            session.rollback()
            status, alert = "failed", "The audit log could not be written. See the logs."
            log.exception("could not write the audit log", extra={"run_id": run_id})
        run.status, run.alert, run.finished_at = status, alert, utcnow()
        session.commit()
