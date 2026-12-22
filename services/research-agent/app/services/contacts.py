"""Emails and phone numbers read from a company's own pages, each with the evidence for it.

Only values that a visitor to the page could see or copy are returned: a mailto: or tel: link, schema.org
JSON-LD, text on the page, an address written as "name [at] domain [dot] com", or a Cloudflare-protected
address decoded from the page's own data-cfemail value. Nothing is ever guessed or built from a pattern:
no "info@" + domain, no email-finder lookups. A value that is not on the page does not exist.
"""

import re
from dataclasses import asdict, dataclass

from app.adapters.web.fetch import Page, Site
from app.services.fit import is_business_email

# Mailboxes that belong to an office, not to a person. Ranked in this order.
ROLE_MAILBOXES = (
    "info", "contact", "admissions", "admission", "enquiry", "enquiries", "inquiry", "office", "principal",
    "hello", "sales", "support", "admin", "helpdesk", "ops", "operations",
)
METHOD_ORDER = {"mailto": 0, "structured data": 1, "tel": 1, "decoded": 2, "text": 3}

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")
# Only numbers written as phone numbers (+91 or a leading 0), so PIN codes and GST numbers are not picked up.
_PHONE = re.compile(r"(?<![\w+])(?:\+\s?91|0)[\s().-]*(?:\d[\s().-]*){9}\d(?!\d)")
_AT = r"[\[\(\{]\s*(?:at|AT)\s*[\]\)\}]"
_DOT = r"[\[\(\{]\s*(?:dot|DOT)\s*[\]\)\}]"
_OBFUSCATED = re.compile(
    rf"([A-Za-z0-9][A-Za-z0-9._%+-]*)\s*{_AT}\s*([A-Za-z0-9-]+(?:\s*(?:{_DOT}|\.)\s*[A-Za-z0-9-]+)+)"
)
_DOT_WORD = re.compile(rf"\s*{_DOT}\s*")


@dataclass(frozen=True)
class Hit:
    kind: str  # "email" or "phone"
    value: str  # an address, or a +91 number
    source_url: str
    fetched_at: str
    snippet: str  # exactly what the page shows
    method: str  # mailto, tel, structured data, text or decoded
    role: bool = False  # an email only: an office mailbox such as info@ or admissions@

    def evidence(self) -> dict[str, object]:
        out = {k: v for k, v in asdict(self).items() if k not in ("kind", "role")}
        if self.kind == "email":
            out["kind"] = "role" if self.role else "personal"
        return out


def normalise_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("0091"):
        digits = digits[4:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] != "0" and len(set(digits)) > 2 and digits not in ("1234567890", "9876543210"):
        return "+91" + digits
    return None


def _line(text: str, start: int, end: int) -> str:
    """The line of page text a match came from: the exact snippet shown as evidence."""
    a = text.rfind("\n", 0, start) + 1
    b = text.find("\n", end)
    return " ".join(text[a : b if b >= 0 else len(text)].split())[:240]


def _own_domain(address: str, domain: str) -> bool:
    host = address.rpartition("@")[2]
    return host == domain or host.endswith("." + domain)


def _page_hits(page: Page, domain: str) -> list[Hit]:
    at = page.fetched_at or ""
    hits: list[Hit] = []

    def email(raw: str, method: str, snippet: str) -> None:
        address = raw.strip().lower().rstrip(".")
        if _EMAIL.fullmatch(address) and is_business_email(address) and _own_domain(address, domain):
            role = address.split("@")[0] in ROLE_MAILBOXES
            hits.append(Hit("email", address, page.url, at, snippet, method, role))

    def phone(raw: str, method: str, snippet: str) -> None:
        if number := normalise_phone(raw):
            hits.append(Hit("phone", number, page.url, at, snippet, method))

    for raw in page.emails:
        email(raw, "mailto", f"mailto:{raw}")
    for raw in page.phones:
        phone(raw, "tel", f"tel:{raw}")
    for kind, value, method, snippet in page.finds:
        (email if kind == "email" else phone)(value, method, snippet)
    for m in _OBFUSCATED.finditer(page.text):
        domain_part = _DOT_WORD.sub(".", re.sub(r"\s*\.\s*", ".", m.group(2)))
        email(f"{m.group(1)}@{domain_part}", "decoded", _line(page.text, m.start(), m.end()))
    for m in _EMAIL.finditer(page.text):
        email(m.group(0), "text", _line(page.text, m.start(), m.end()))
    for m in _PHONE.finditer(page.text):
        phone(m.group(0), "text", _line(page.text, m.start(), m.end()))
    return hits


def collect(site: Site) -> tuple[list[Hit], list[Hit]]:
    """(emails, phones) found on the site's pages, one entry per value, best evidence first.
    Office mailboxes (info@, admissions@) rank above personal ones."""
    best: dict[tuple[str, str], Hit] = {}
    for page in site.pages:
        for hit in _page_hits(page, site.domain):
            key = (hit.kind, hit.value)
            old = best.get(key)
            if old is None or METHOD_ORDER[hit.method] < METHOD_ORDER[old.method]:
                best[key] = hit

    def rank(hit: Hit) -> tuple[int, int]:
        local = hit.value.split("@")[0]
        return (0 if hit.role else 1, ROLE_MAILBOXES.index(local) if local in ROLE_MAILBOXES else len(ROLE_MAILBOXES))

    emails = sorted((h for h in best.values() if h.kind == "email"), key=rank)
    phones = [h for h in best.values() if h.kind == "phone"]
    return emails, phones


def _undo_obfuscation(m: "re.Match[str]") -> str:
    domain_part = _DOT_WORD.sub(".", re.sub(r"\s*\.\s*", ".", m.group(2)))
    return f"{m.group(1)}@{domain_part}"


def _decoded_text(page: Page) -> str:
    """The page's text with its own obfuscation undone, as a visitor would read it."""
    text = _OBFUSCATED.sub(_undo_obfuscation, page.text)
    extra = " ".join([*page.emails, *page.phones, *(value for _, value, _, _ in page.finds)])
    return f"{text} {extra}".lower()


def appears_in(page: Page, value: str) -> bool:
    """Is `value` really on this page, after the page's own decoding? A value a model reports that fails
    this check is dropped. An address must be written on the page; a number's digits must be in its text."""
    wanted = value.strip().lower()
    text = _decoded_text(page)
    if "@" in wanted:
        return _EMAIL.fullmatch(wanted) is not None and wanted in text
    number = normalise_phone(value)
    return bool(number) and number[3:] in re.sub(r"\D", "", text)
