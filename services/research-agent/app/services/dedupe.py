"""Matches a newly found company against the ones already known."""
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import phonenumbers

from app import geo

FUZZY_THRESHOLD = 0.92
_LEGAL = {"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "gmbh", "llc", "plc"}


def normalize_domain(value: str | None) -> str | None:
    if not value:
        return None
    host = re.sub(r"^[a-z]+://", "", value.strip().lower()).split("/")[0]
    return host.removeprefix("www.") or None


def normalize_gst(value: str | None) -> str | None:
    cleaned = re.sub(r"[^0-9A-Za-z]", "", value or "").upper()
    return cleaned or None


def normalize_phone(value: str | None) -> str | None:
    """The number as it is compared: without its country code and without the 0 a country puts before a national
    number, so "+49 30 1234" and "030 1234" are the same telephone."""
    text = (value or "").strip()
    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    if text.startswith("+") or digits.startswith("00"):
        try:
            return str(phonenumbers.parse("+" + digits.removeprefix("00"), None).national_number)
        except phonenumbers.NumberParseException:
            pass
    return digits.lstrip("0") or None


_BRACKETS = re.compile(r"\(([^()]{2,40})\)")


def normalize_name(value: str) -> str:
    # A country in brackets is part of the legal name, not of what the organisation is called: "Acme (<country>) Ltd".
    value = _BRACKETS.sub(lambda m: " " if geo.country_code(m.group(1).strip()) else m.group(0), value)
    # Keep letters, digits and combining marks: Tamil vowel signs are marks (category M).
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    text = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)
    return " ".join(w for w in text.split() if w not in _LEGAL)


def _exact_words(name: str) -> list[str]:
    """Words where one different character means a different company: numbers and short initials."""
    return sorted(w for w in name.split() if w != "and" and (len(w) <= 3 or any(c.isdigit() for c in w)))


def normalize_address(value: str | None) -> str | None:
    """None for an address too short to point at one building, such as only a locality and a city."""
    words = normalize_name(value or "").split()
    return " ".join(words) if len(words) >= 4 else None


def _similar(a: str, b: str) -> bool:
    """For two names at one address: an office block holds many companies, so the names must agree too."""
    fewer, more = sorted((set(a.split()), set(b.split())), key=len)
    if len(fewer) >= 2 and fewer <= more:
        return True
    return _exact_words(a) == _exact_words(b) and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85


@dataclass(frozen=True)
class Match:
    company_id: int
    matched_on: str


@dataclass
class DedupeIndex:
    domains: dict[str, int] = field(default_factory=dict)
    gsts: dict[str, int] = field(default_factory=dict)
    phones: dict[str, list[tuple[int, str | None]]] = field(default_factory=dict)
    names: dict[str, list[tuple[str, int, str | None]]] = field(default_factory=dict)

    addresses: dict[str, list[tuple[str, int, str | None]]] = field(default_factory=dict)

    def add(
        self, company_id: int, name: str, city: str | None, domain: str | None, gst: str | None, phone: str | None,
        address: str | None = None,
    ) -> None:
        gst = normalize_gst(gst)
        if d := normalize_domain(domain):
            self.domains.setdefault(d, company_id)
        if gst:
            self.gsts.setdefault(gst, company_id)
        if p := normalize_phone(phone):
            self.phones.setdefault(p, []).append((company_id, gst))
        if n := normalize_name(name):
            self.names.setdefault((city or "").casefold(), []).append((n, company_id, gst))
            if a := normalize_address(address):
                self.addresses.setdefault(a, []).append((n, company_id, gst))

    def find(
        self, name: str, city: str | None, domain: str | None, gst: str | None, phone: str | None,
        address: str | None = None,
    ) -> Match | None:
        gst = normalize_gst(gst)
        for value, index, label in (
            (normalize_domain(domain), self.domains, "domain"),
            (gst, self.gsts, "gst_number"),
        ):
            if value and value in index:
                return Match(index[value], label)
        for company_id, known_gst in self.phones.get(normalize_phone(phone) or "", []):
            if gst and known_gst and gst != known_gst:
                continue  # a shared number does not outweigh two different GST numbers
            return Match(company_id, "phone")
        wanted = normalize_name(name)
        if not wanted:
            return None
        for known, company_id, known_gst in self.addresses.get(normalize_address(address) or "", []):
            if not (gst and known_gst and gst != known_gst) and _similar(known, wanted):
                return Match(company_id, "address")
        matcher = SequenceMatcher(autojunk=False)
        matcher.set_seq2(wanted)
        for known, company_id, known_gst in self.names.get((city or "").casefold(), []):
            if gst and known_gst and gst != known_gst:
                continue  # two different GST numbers are two different companies
            if known.replace(" ", "") == wanted.replace(" ", ""):
                return Match(company_id, "company_name")  # "A B C Logistics" and "ABC Logistics"
            if _exact_words(known) != _exact_words(wanted):
                continue
            matcher.set_seq1(known)
            if (
                matcher.real_quick_ratio() >= FUZZY_THRESHOLD
                and matcher.quick_ratio() >= FUZZY_THRESHOLD
                and matcher.ratio() >= FUZZY_THRESHOLD
            ):
                return Match(company_id, "company_name")
        return None
