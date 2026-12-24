"""What may be saved about an organisation, and the evidence kept for every value.

Nothing here trusts a model or a search result. A name, address or kind of organisation counts only if the text
is really on a page that was fetched in this run, and every value carries the page it was read from, when, the
exact words, whether that page is a primary or a secondary source, and how the value was read.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app import geo, sources
from app.adapters.web.fetch import Page, Site
from app.services import contacts

ENRICHED = "Enriched"
NEEDS_REVIEW = "Needs review"

VERIFIED, UNVERIFIED, NOT_FOUND = "verified", "unverified", "not_found"

PARKED_PHRASES = (
    "domain is for sale", "domain for sale", "buy this domain", "this domain is parked", "domain parking",
    "this domain may be for sale", "website coming soon", "account suspended", "default web page",
)
# Words of a company's legal form or of a page heading: a name made only of these identifies nobody.
GENERIC_NAME_WORDS = frozenset({
    "services", "service", "agency", "agents", "agent", "international", "global", "company", "co", "pvt", "private",
    "ltd", "limited", "llp", "inc", "group", "solutions", "and", "the", "best", "top", "home", "welcome", "official",
    "website", "site", "page", "gmbh", "ag", "sa", "srl", "bv", "plc", "llc", "corp", "corporation",
})
_LEGAL_ENDINGS = {"pvt", "private", "ltd", "limited", "llp", "inc", "p", "opc", "gmbh", "ag", "sa", "srl", "bv", "plc", "llc"}


def words(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split())


def _contains(text: str, phrase: str) -> bool:
    needle = words(phrase)
    return bool(needle) and f" {needle} " in f" {words(text)} "


def _page_with(site: Site, phrase: str) -> Page | None:
    return next((p for p in site.pages if _contains(p.text, phrase)), None)


def is_company_domain(domain: str | None, *, any_organisation: bool = False) -> bool:
    """Could this web address be a company's own? Anything but a site that is never read or a known listing site
    (app/sources.py). With `any_organisation`, government and education addresses count too: a search for
    organisations of any kind can have them as leads."""
    if not sources.is_own_site_candidate(domain):
        return False
    return any_organisation or not geo.is_public_body(domain)


def snippet_of(text: str, value: str | None, size: int = 240) -> str | None:
    """The line of a page that holds a value: the exact words shown as its evidence."""
    if not value:
        return None
    needle = words(value)
    if not needle:
        return None
    for line in text.split("\n"):
        if f" {needle} " in f" {words(line)} ":
            return " ".join(line.split())[:size]
    return " ".join(value.split())[:size]


def proof(value: str | None, source_url: str | None, *, verified: bool = True, fetched_at: str | None = None,
          snippet: str | None = None, method: str | None = None, source_type: str | None = None,
          own_domain: str | None = None, **extra: Any) -> dict[str, Any]:
    """One value with its evidence, or the plain statement that it was not found."""
    if not value:
        return {"status": NOT_FOUND, "value": None, "source_url": None, "note": sources.NOT_FOUND}
    from app.adapters.web.fetch import domain_of

    kind = source_type or sources.kind_of(domain_of(source_url or "") or "", own_domain)
    out = {
        "status": VERIFIED if verified and kind == sources.PRIMARY else UNVERIFIED, "value": value, "source_url": source_url,
        "source_type": kind, "fetched_at": fetched_at, "snippet": snippet, "method": method,
    }
    if kind == sources.SECONDARY:
        out["note"] = sources.UNCONFIRMED
    return out | {k: v for k, v in extra.items() if v is not None}


@dataclass(frozen=True)
class Company:
    name: str
    name_source: str
    website: str
    city_source: str | None
    city_as_written: str | None
    business_type: str | None
    type_verified: bool
    type_evidence: str | None
    type_source: str | None
    address: str | None
    address_source: str | None
    emails: list[tuple[str, str]]  # (address, page it is on)
    phones: list[tuple[str, str]]  # (number in international form, page it is on)
    location_required: bool = True  # False when the owner gave websites, or asked for the whole world
    searched_for: str | None = None  # the kind of organisation asked for
    email_hits: tuple[contacts.Hit, ...] = ()  # every email with its evidence, best first
    phone_hits: tuple[contacts.Hit, ...] = ()
    domain: str | None = None
    fetched: dict[str, str] = field(default_factory=dict)  # {page address: when it was fetched}
    snippets: dict[str, str | None] = field(default_factory=dict)  # {field: the exact words}
    methods: dict[str, str | None] = field(default_factory=dict)  # {field: how it was read}
    location_verified: bool = True  # False: the place is mentioned but not shown as where the organisation is
    country: str | None = None  # two-letter code, read from the site
    country_source: str | None = None
    coordinates: list[float] | None = None

    def status(self) -> str:
        located = (self.city_source and self.location_verified) or not self.location_required
        if located and self.type_verified and (self.emails or self.phones):
            return ENRICHED
        return NEEDS_REVIEW

    def evidence(self, city: str | None) -> dict[str, Any]:
        own = self.domain

        def one(name: str, value: str | None, source: str | None, verified: bool = True, **extra: Any) -> dict[str, Any]:
            return proof(value, source, verified=verified, fetched_at=self.fetched.get(source or ""),
                         snippet=self.snippets.get(name), method=self.methods.get(name) or "text", own_domain=own, **extra)

        def contact(hits: tuple[contacts.Hit, ...], pair: tuple[str | None, str | None]) -> dict[str, Any]:
            hit = next((h for h in hits if h.value == pair[0]), None)
            if hit is None:
                return proof(pair[0], pair[1], fetched_at=self.fetched.get(pair[1] or ""), method="text", own_domain=own)
            return proof(hit.value, hit.source_url, fetched_at=hit.fetched_at, snippet=hit.snippet, method=hit.method,
                         source_type=hit.source_type)

        email = self.emails[0] if self.emails else (None, None)
        phone = self.phones[0] if self.phones else (None, None)
        return {
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "checked_by": "code",  # read and checked by fixed rules; "code and model" when a model helped read a contact
            "searched_city": city if self.location_required else None,
            **({"searched_for": self.searched_for} if self.searched_for else {}),
            **({"country": self.country, "country_source": self.country_source} if self.country else {}),
            **({"coordinates": self.coordinates} if self.coordinates else {}),
            "contacts": {
                "emails": [h.evidence() for h in self.email_hits],
                "phones": [h.evidence() for h in self.phone_hits],
            },
            "fields": {
                "company_name": one("company_name", self.name, self.name_source),
                "website": proof(self.website, self.website, fetched_at=self.fetched.get(self.website), method="opened",
                                 source_type=sources.PRIMARY, snippet=self.website),
                "location": one("location", self.city_as_written, self.city_source, self.location_verified),
                "address": one("address", self.address, self.address_source),
                "business_type": one("business_type", self.business_type, self.type_source, self.type_verified,
                                     quote=self.type_evidence),
                "email": contact(self.email_hits, email),
                "phone": contact(self.phone_hits, phone),
            },
        }
