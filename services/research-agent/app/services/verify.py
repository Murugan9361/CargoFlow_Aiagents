"""Decides what may be saved about a company, by checking it against the company's own website.

Nothing here trusts the model. A name, address or business type it reports counts only if the
text is really on the site, and emails and phone numbers are read from the pages by this code.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app import cities
from app.adapters.web.extract import Claim
from app.adapters.web.fetch import Page, Site
from app.services.fit import is_business_email

ENRICHED = "Enriched"
NEEDS_REVIEW = "Needs review"

VERIFIED, UNVERIFIED, NOT_FOUND = "verified", "unverified", "not_found"

# Directories, marketplaces and social sites list companies. They are never a company's own website.
NOT_COMPANY_SITES = frozenset({
    "indiamart.com", "justdial.com", "tradeindia.com", "sulekha.com", "exportersindia.com", "zaubacorp.com",
    "tofler.in", "thecompanycheck.com", "instafinancials.com", "indiafilings.com", "yellowpages.in", "asklaila.com",
    "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "youtube.com", "pinterest.com",
    "wikipedia.org", "quora.com", "reddit.com", "medium.com", "blogspot.com", "wordpress.com",
    "naukri.com", "indeed.com", "glassdoor.com", "glassdoor.co.in", "ambitionbox.com", "shine.com",
    "google.com", "google.co.in", "bing.com", "goodfirms.co", "clutch.co", "volza.com", "seair.co.in",
    "dnb.com", "apollo.io", "zoominfo.com", "rocketreach.co", "lusha.com", "crunchbase.com",
    # Listing sites for colleges, hospitals, hotels and restaurants.
    "collegedunia.com", "shiksha.com", "careers360.com", "collegedekho.com", "getmyuni.com", "practo.com",
    "lybrate.com", "credihealth.com", "booking.com", "tripadvisor.com", "tripadvisor.in", "makemytrip.com",
    "goibibo.com", "agoda.com", "zomato.com", "swiggy.com",
    "collegesearch.in", "targetstudy.com", "collegebatch.com", "edudwar.com", "indiacom.com", "grotal.com",
    "magicbricks.com", "99acres.com", "housing.com", "trivago.in", "trivago.com", "mouthshut.com", "yelp.com",
    "kompass.com", "themanifest.com", "designrush.com", "mapsofindia.com", "indiatimes.com", "britannica.com",
    "merriam-webster.com", "cambridge.org", "wikidata.org", "indiacollegeshub.com", "cghshospitals.com",
    "pmjayhospitals.com", "builtinchennai.in", "tamilagam.in",
    "logisticscompaniesdirectory.com", "cargolinked.com", "fundoodata.com", "easyleadz.com", "signalhire.com",
    "tradekey.com", "alibaba.com", "made-in-china.com", "ensun.io", "nicelocal.in", "threebestrated.in",
    "sitejabber.com", "f6s.com", "urbanpro.com",
})
BLOCKED_SUFFIXES = (".gov.in", ".nic.in", ".gov", ".edu", ".ac.in")

# The only kinds of company a real search may save.
TARGET_TYPES = frozenset({"Forwarder", "CHA", "NVOCC", "3PL"})

TYPE_WORDS = {
    "Forwarder": ("freight forward", "forwarding", "forwarder"),
    "CHA": ("cha", "custom house agent", "customs house agent", "customs broker", "customs clearance", "custom clearance", "clearing agent"),
    "NVOCC": ("nvocc", "non vessel operating"),
    "3PL": ("3pl", "third party logistics", "warehousing", "contract logistics"),
    "Courier": ("courier",),
}
LOGISTICS_WORDS = (
    "freight", "logistics", "cargo", "forwarding", "forwarder", "customs", "nvocc", "3pl",
    "warehousing", "courier", "shipping", "clearing", "transport",
)
PARKED_PHRASES = (
    "domain is for sale", "domain for sale", "buy this domain", "this domain is parked", "domain parking",
    "this domain may be for sale", "website coming soon", "account suspended", "default web page",
)
# A name made only of these words identifies nobody.
GENERIC_NAME_WORDS = frozenset({
    "logistics", "logistic", "freight", "cargo", "shipping", "services", "service", "forwarders", "forwarder",
    "forwarding", "transport", "courier", "couriers", "clearing", "agency", "agents", "agent", "india", "indian",
    "international", "global", "company", "co", "pvt", "private", "ltd", "limited", "llp", "inc", "group",
    "solutions", "and", "the", "best", "top", "home", "welcome", "lines", "line", "express", "customs",
})
_LEGAL_ENDINGS = {"pvt", "private", "ltd", "limited", "llp", "inc", "p", "opc"}
ROLE_MAILBOXES = ("info", "contact", "sales", "enquiry", "enquiries", "inquiry", "office", "admin", "support", "hello", "ops", "operations")

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")
# Only numbers written as phone numbers (+91 or a leading 0), so PIN codes and GST numbers are not picked up.
_PHONE = re.compile(r"(?<![\w+])(?:\+\s?91|0)[\s().-]*(?:\d[\s().-]*){9}\d(?!\d)")


def words(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split())


def _contains(text: str, phrase: str) -> bool:
    needle = words(phrase)
    return bool(needle) and f" {needle} " in f" {words(text)} "


def _page_with(site: Site, phrase: str) -> Page | None:
    return next((p for p in site.pages if _contains(p.text, phrase)), None)


# Web addresses only a government body or a recognised Indian institution can register.
OFFICIAL_SUFFIXES = (".gov.in", ".nic.in", ".ac.in", ".edu.in", ".res.in")


def is_company_domain(domain: str | None, *, any_organisation: bool = False) -> bool:
    """With any_organisation, college and government domains count too: they can be leads themselves."""
    if not domain or "." not in domain or (not any_organisation and domain.endswith(BLOCKED_SUFFIXES)):
        return False
    return not any(domain == d or domain.endswith("." + d) for d in NOT_COMPANY_SITES)


def precheck(site: Site) -> str | None:
    """A reason to reject the site before any money is spent on the model, or None."""
    text = words(" ".join(p.text for p in site.pages))
    if len(text) < 200:
        return "too little content"
    if any(words(phrase) in text for phrase in PARKED_PHRASES):
        return "parked or placeholder website"
    if not any(w in text for w in LOGISTICS_WORDS):
        return "nothing about logistics on the website"
    return None


def _name_on_site(site: Site, name: str | None) -> tuple[str, Page] | None:
    if not name:
        return None
    tokens = words(name).split()
    while tokens and tokens[-1] in _LEGAL_ENDINGS:
        tokens.pop()
    if not any(t not in GENERIC_NAME_WORDS and len(t) >= 2 for t in tokens):
        return None
    page = _page_with(site, " ".join(tokens))
    return (" ".join(name.split())[:255], page) if page else None


def _emails(site: Site) -> list[tuple[str, str]]:
    found: dict[str, str] = {}
    for page in site.pages:
        for raw in (*page.emails, *_EMAIL.findall(page.text)):
            address = raw.strip().lower().rstrip(".")
            if not _EMAIL.fullmatch(address) or not is_business_email(address):
                continue
            host = address.rpartition("@")[2]
            if host == site.domain or host.endswith("." + site.domain):
                found.setdefault(address, page.url)

    def rank(item: tuple[str, str]) -> int:
        local = item[0].split("@")[0]
        return ROLE_MAILBOXES.index(local) if local in ROLE_MAILBOXES else len(ROLE_MAILBOXES)

    return sorted(found.items(), key=rank)


def _phones(site: Site) -> list[tuple[str, str]]:
    found: dict[str, str] = {}
    for page in site.pages:
        for raw in (*page.phones, *_PHONE.findall(page.text)):
            digits = re.sub(r"\D", "", raw)
            if digits.startswith("0091"):
                digits = digits[4:]
            elif len(digits) == 12 and digits.startswith("91"):
                digits = digits[2:]
            elif len(digits) == 11 and digits.startswith("0"):
                digits = digits[1:]
            if len(digits) == 10 and digits[0] != "0" and len(set(digits)) > 2 and digits not in ("1234567890", "9876543210"):
                found.setdefault("+91" + digits, page.url)
    return list(found.items())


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
    phones: list[tuple[str, str]]  # (+91 number, page it is on)
    location_required: bool = True  # False when the owner gave websites and no city
    searched_for: str | None = None  # the category of a general search

    def status(self) -> str:
        if (self.city_source or not self.location_required) and self.type_verified and (self.emails or self.phones):
            return ENRICHED
        return NEEDS_REVIEW

    def evidence(self, city: str | None) -> dict[str, Any]:
        def field(value: str | None, source: str | None, verified: bool = True, **extra: Any) -> dict[str, Any]:
            if not value:
                return {"status": NOT_FOUND, "value": None, "source_url": None}
            return {"status": VERIFIED if verified else UNVERIFIED, "value": value, "source_url": source, **extra}

        email = self.emails[0] if self.emails else (None, None)
        phone = self.phones[0] if self.phones else (None, None)
        return {
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "searched_city": city,
            **({"searched_for": self.searched_for} if self.searched_for else {}),
            "fields": {
                "company_name": field(self.name, self.name_source),
                "website": field(self.website, self.website),
                "location": field(self.city_as_written, self.city_source),
                "address": field(self.address, self.address_source),
                "business_type": field(self.business_type, self.type_source, self.type_verified, quote=self.type_evidence),
                "email": field(email[0], email[1]),
                "phone": field(phone[0], phone[1]),
            },
        }


def _is_indian(site: Site) -> bool:
    if site.domain.endswith(".in") or _phones(site):
        return True
    text = " ".join(p.text for p in site.pages)
    return _contains(text, "india") or any(_contains(text, n) for names in cities.load().values() for n in names)


def check(site: Site, claim: Claim, city: str) -> Company | None:
    """The verifiable facts about the company behind `site`, or None if there is no such company to save."""
    if not claim.is_logistics_company or claim.business_type not in TARGET_TYPES or not _is_indian(site):
        return None
    named = _name_on_site(site, claim.company_name)
    if not named:
        return None
    name, name_page = named

    city_page, city_written = None, None
    for page in site.pages:
        if written := cities.address_in(page.text, city):
            city_page, city_written = page, written
            break

    type_verified, type_evidence, type_source = False, None, None
    if claim.business_type and claim.business_type_quote:
        page = _page_with(site, claim.business_type_quote)
        if page and any(w in words(claim.business_type_quote) for w in TYPE_WORDS[claim.business_type]):
            if claim.business_type != "CHA" or _contains(claim.business_type_quote, "cha") or any(
                w in words(claim.business_type_quote) for w in TYPE_WORDS["CHA"][1:]
            ):
                type_verified, type_evidence, type_source = True, claim.business_type_quote[:300], page.url

    address = address_source = None
    if claim.address and len(words(claim.address).split()) >= 3:
        if page := _page_with(site, claim.address):
            address, address_source = " ".join(claim.address.split())[:500], page.url

    return Company(
        name=name, name_source=name_page.url, website=site.pages[0].url,
        city_source=city_page.url if city_page else None, city_as_written=city_written,
        business_type=claim.business_type, type_verified=type_verified,
        type_evidence=type_evidence, type_source=type_source,
        address=address, address_source=address_source,
        emails=_emails(site), phones=_phones(site),
    )
