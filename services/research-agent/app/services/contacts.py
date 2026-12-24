"""Emails and phone numbers read from a page, each with the evidence for it.

Only values that a visitor to the page could see or copy are returned: a mailto: or tel: link, schema.org
JSON-LD, text on the page, an address written as "name [at] domain [dot] com", or a Cloudflare-protected
address decoded from the page's own data-cfemail value. Nothing is ever guessed or built from a pattern:
no "info@" + domain, no email-finder lookups. A value that is not on the page does not exist.

Phone numbers of any country are read with the phonenumbers library: a number is kept only if it is a valid
number for the country the organisation is in (or is written with its country code), and is stored in the
international form (+country code, number). Only an organisation's own contact points are kept: a mailbox that
is one person's name (first.last@) is left out.
"""

import re
from dataclasses import asdict, dataclass

import phonenumbers
from phonenumbers import Leniency, PhoneNumberFormat, PhoneNumberMatcher

from app import geo, sources
from app.adapters.web.fetch import Page, Site
from app.services.fit import is_business_email

# Mailboxes that belong to an office, not to a person. Ranked in this order.
ROLE_MAILBOXES = (
    "info", "contact", "admissions", "admission", "enquiry", "enquiries", "inquiry", "office", "principal",
    "registrar", "hello", "sales", "support", "admin", "helpdesk", "ops", "operations", "reception", "mail",
    "kontakt", "contacto", "contato", "secretaria", "sekretariat", "service", "booking", "reservations", "press",
)
METHOD_ORDER = {"mailto": 0, "structured data": 1, "tel": 1, "decoded": 2, "text": 3}

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")
_AT = r"[\[\(\{]\s*(?:at|AT)\s*[\]\)\}]"
_DOT = r"[\[\(\{]\s*(?:dot|DOT)\s*[\]\)\}]"
_OBFUSCATED = re.compile(
    rf"([A-Za-z0-9][A-Za-z0-9._%+-]*)\s*{_AT}\s*([A-Za-z0-9-]+(?:\s*(?:{_DOT}|\.)\s*[A-Za-z0-9-]+)+)"
)
_DOT_WORD = re.compile(rf"\s*{_DOT}\s*")
# first.last@ or first_last@: one person's own mailbox, which this service does not collect.
_PERSON_MAILBOX = re.compile(r"^[a-z]{2,}[._][a-z]{2,}(?:[._][a-z]{2,})?$")


@dataclass(frozen=True)
class Hit:
    kind: str  # "email" or "phone"
    value: str  # an address, or a number in international form
    source_url: str
    fetched_at: str
    snippet: str  # exactly what the page shows
    method: str  # mailto, tel, structured data, text or decoded
    role: bool = False  # an email only: an office mailbox such as info@ or admissions@
    source_type: str = sources.PRIMARY  # primary (its own website or a public body) or secondary

    def evidence(self) -> dict[str, object]:
        out = {k: v for k, v in asdict(self).items() if k not in ("kind", "role")}
        if self.kind == "email":
            out["kind"] = "role" if self.role else "general"
        return out


def normalise_phone(raw: str, region: str | None = None) -> str | None:
    """The number in international form ("+4930123456"), or None if it is not a valid phone number. A number
    written without its country code is read as one of `region` (a two-letter country code)."""
    text = (raw or "").strip()
    if text.startswith("00"):
        text = "+" + text[2:]
    try:
        number = phonenumbers.parse(text, None if text.startswith("+") else region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)


def phone_country(number: str | None) -> str | None:
    """The country a stored number belongs to, from its country code."""
    try:
        code = phonenumbers.region_code_for_number(phonenumbers.parse(number or "", None))
    except phonenumbers.NumberParseException:
        return None
    return code if code and geo.country_name(code) else None


def phones_in(text: str, region: str | None = None) -> list[tuple[str, int, int]]:
    """(number in international form, start, end) for every valid phone number written in the text."""
    found = []
    try:
        for match in PhoneNumberMatcher(text, region, leniency=Leniency.VALID):
            found.append((phonenumbers.format_number(match.number, PhoneNumberFormat.E164), match.start, match.end))
    except Exception:  # the library refuses some very long inputs: no number is better than a wrong one
        return found
    return found


def region_of(site: Site, country: str | None = None) -> str | None:
    """The country whose phone format the site's numbers are read in: what the site declares, then its web
    address's ending, then the country that was searched."""
    for page in site.pages:
        for key, value in page.declared:
            if key == "country" and (code := (value.upper() if len(value) == 2 and geo.country_name(value) else geo.country_code(value))):
                return code
    return geo.suffix_country(site.domain) or country


def _line(text: str, start: int, end: int) -> str:
    """The line of page text a match came from: the exact snippet shown as evidence."""
    a = text.rfind("\n", 0, start) + 1
    b = text.find("\n", end)
    return " ".join(text[a : b if b >= 0 else len(text)].split())[:240]


def _own_domain(address: str, domain: str) -> bool:
    host = address.rpartition("@")[2]
    return host == domain or host.endswith("." + domain) or domain.endswith("." + host)


def is_role(address: str) -> bool:
    return address.split("@")[0].lower() in ROLE_MAILBOXES


def is_personal(address: str) -> bool:
    local = address.split("@")[0].lower()
    return local not in ROLE_MAILBOXES and bool(_PERSON_MAILBOX.fullmatch(local))


def _page_hits(page: Page, domain: str | None, region: str | None, source_type: str = sources.PRIMARY) -> list[Hit]:
    at = page.fetched_at or ""
    hits: list[Hit] = []

    def email(raw: str, method: str, snippet: str) -> None:
        address = raw.strip().lower().rstrip(".")
        if not (_EMAIL.fullmatch(address) and is_business_email(address)) or is_personal(address):
            return
        if domain is not None and not _own_domain(address, domain):
            return
        hits.append(Hit("email", address, page.url, at, snippet, method, is_role(address), source_type))

    def phone(raw: str, method: str, snippet: str) -> None:
        if number := normalise_phone(raw, region):
            hits.append(Hit("phone", number, page.url, at, snippet, method, source_type=source_type))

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
    for number, start, end in phones_in(page.text, region):
        hits.append(Hit("phone", number, page.url, at, _line(page.text, start, end), "text", source_type=source_type))
    return hits


def collect(site: Site, country: str | None = None) -> tuple[list[Hit], list[Hit]]:
    """(emails, phones) found on the site's pages, one entry per value, best evidence first.
    Office mailboxes (info@, admissions@) rank above others."""
    region = region_of(site, country)
    best: dict[tuple[str, str], Hit] = {}
    for page in site.pages:
        for hit in _page_hits(page, site.domain, region):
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


def in_text(text: str, url: str, fetched_at: str, region: str | None, source_type: str = sources.SECONDARY) -> list[Hit]:
    """Contacts written in a piece of text that is not the organisation's own page: one entry of a list or a
    directory. They are leads to follow, kept as "secondary source, unconfirmed" until its own website shows them."""
    page = Page(url=url, text=text, fetched_at=fetched_at)
    return _page_hits(page, None, region, source_type)


def _undo_obfuscation(m: "re.Match[str]") -> str:
    domain_part = _DOT_WORD.sub(".", re.sub(r"\s*\.\s*", ".", m.group(2)))
    return f"{m.group(1)}@{domain_part}"


def _decoded_text(page: Page) -> str:
    """The page's text with its own obfuscation undone, as a visitor would read it."""
    text = _OBFUSCATED.sub(_undo_obfuscation, page.text)
    extra = " ".join([*page.emails, *page.phones, *(value for _, value, _, _ in page.finds)])
    return f"{text} {extra}".lower()


def appears_in(page: Page, value: str, region: str | None = None) -> bool:
    """Is `value` really on this page, after the page's own decoding? A value a model reports that fails
    this check is dropped. An address must be written on the page; a number's own digits must be in its text."""
    wanted = value.strip().lower()
    text = _decoded_text(page)
    if "@" in wanted:
        return _EMAIL.fullmatch(wanted) is not None and wanted in text
    number = normalise_phone(value, region)
    if not number:
        return False
    try:
        national = str(phonenumbers.parse(number, None).national_number)
    except phonenumbers.NumberParseException:
        return False
    return len(national) >= 5 and national in re.sub(r"\D", "", text)
