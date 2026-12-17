"""Matches a newly found company against the ones already known."""
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

FUZZY_THRESHOLD = 0.92
_LEGAL = {"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "india"}


def normalize_domain(value: str | None) -> str | None:
    if not value:
        return None
    host = re.sub(r"^[a-z]+://", "", value.strip().lower()).split("/")[0]
    return host.removeprefix("www.") or None


def normalize_gst(value: str | None) -> str | None:
    cleaned = re.sub(r"[^0-9A-Za-z]", "", value or "").upper()
    return cleaned or None


def normalize_phone(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits or None


def normalize_name(value: str) -> str:
    # Keep letters, digits and combining marks: Tamil vowel signs are marks (category M).
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    text = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)
    return " ".join(w for w in text.split() if w not in _LEGAL)


@dataclass(frozen=True)
class Match:
    company_id: int
    matched_on: str


@dataclass
class DedupeIndex:
    domains: dict[str, int] = field(default_factory=dict)
    gsts: dict[str, int] = field(default_factory=dict)
    phones: dict[str, int] = field(default_factory=dict)
    names: dict[str, list[tuple[str, int, str | None]]] = field(default_factory=dict)

    def add(
        self, company_id: int, name: str, city: str | None, domain: str | None, gst: str | None, phone: str | None
    ) -> None:
        gst = normalize_gst(gst)
        if d := normalize_domain(domain):
            self.domains.setdefault(d, company_id)
        if gst:
            self.gsts.setdefault(gst, company_id)
        if p := normalize_phone(phone):
            self.phones.setdefault(p, company_id)
        if n := normalize_name(name):
            self.names.setdefault((city or "").casefold(), []).append((n, company_id, gst))

    def find(
        self, name: str, city: str | None, domain: str | None, gst: str | None, phone: str | None
    ) -> Match | None:
        gst = normalize_gst(gst)
        for value, index, label in (
            (normalize_domain(domain), self.domains, "domain"),
            (gst, self.gsts, "gst_number"),
            (normalize_phone(phone), self.phones, "phone"),
        ):
            if value and value in index:
                return Match(index[value], label)
        wanted = normalize_name(name)
        if not wanted:
            return None
        matcher = SequenceMatcher(autojunk=False)
        matcher.set_seq2(wanted)
        for known, company_id, known_gst in self.names.get((city or "").casefold(), []):
            if gst and known_gst and gst != known_gst:
                continue  # two different GST numbers are two different companies
            matcher.set_seq1(known)
            if (
                matcher.real_quick_ratio() >= FUZZY_THRESHOLD
                and matcher.quick_ratio() >= FUZZY_THRESHOLD
                and matcher.ratio() >= FUZZY_THRESHOLD
            ):
                return Match(company_id, "company_name")
        return None
