"""Lists, directories, rankings and articles: secondary sources.

Such a page may lead to an organisation (its name, and sometimes a link to its own website), and that is all it is
used for. Whatever else it says about the organisation (a phone number, an email) is carried along only as a hint:
it is accepted when the organisation's own website shows the same, kept as "secondary source, unconfirmed" when
the website shows nothing, and shown beside the website's own value when the two disagree.
"""

import re

from app import sources
from app.adapters.web.fetch import Page, domain_of
from app.adapters.web.sources import Candidate
from app.brief import SearchBrief
from app.services import contacts, general, verify

MAX_PER_PAGE = 150
_SPLIT = re.compile(r"\s+[-–—|:]\s+|\s*[,(\[]|\s{2,}|\s+\d{3,}")
_NOISE = re.compile(
    r"(?i)^(?:home|about|contact|login|log in|sign in|sign up|register|search|menu|privacy|terms|cookies?|next|previous|"
    r"read more|more|share|subscribe|advertis\w*|careers?|news|blog|faq|help|sitemap|back to top|download|view all|see all)\b"
)


def name_of(text: str) -> str | None:
    """The organisation named at the start of a list entry: "Alpha Hospital, Old Town - 011 2345" -> "Alpha Hospital"."""
    head = _SPLIT.split(" ".join(text.split()), maxsplit=1)[0].strip(" .·•*#")
    if not 3 <= len(head) <= 90 or len(head.split()) > 10 or _NOISE.match(head) or "@" in head or "://" in head:
        return None
    if not any(c.isalpha() for c in head) or head.isdigit():
        return None
    return head


def _own_site(url: str, page_domain: str | None) -> bool:
    domain = domain_of(url or "")
    return bool(domain) and domain != page_domain and not (page_domain and domain.endswith("." + page_domain)) \
        and sources.is_own_site_candidate(domain)


def candidates(page: Page, brief: SearchBrief, region: str | None, *, source_type: str = sources.SECONDARY,
               ranked_only: bool = False) -> list[Candidate]:
    """The organisations a secondary page names, in the order it lists them. An entry is taken when it links to
    what could be an organisation's own website, when it carries a rank, or when it reads as the kind asked for."""
    kinds = [k for k in general.terms(brief.what, brief.local_terms) if k]
    page_domain = domain_of(page.url)
    found: dict[str, Candidate] = {}

    def add(name: str | None, url: str | None, rank: int, text: str) -> None:
        if len(found) >= MAX_PER_PAGE or (not name and not url):
            return
        key = verify.words(name) if name else (domain_of(url or "") or url or "")
        if not key or key in found:
            return
        hints = tuple((h.kind, h.value, h.snippet) for h in contacts.in_text(text, page.url, page.fetched_at, region))
        found[key] = Candidate(
            url=url, name=name, via=page.url, via_fetched_at=page.fetched_at, via_snippet=" ".join(text.split())[:240],
            via_type=source_type, rank=rank or None, hints=hints,
        )

    for number, text, href in page.entries:
        name = name_of(text)
        url = href if href and _own_site(href, page_domain) else None
        about_kind = name is not None and any(verify._contains(text, k) or (not k.isascii() and k in text.casefold()) for k in kinds)
        if ranked_only and not number:
            continue
        if number or url or about_kind:
            if name or url:
                add(name, url, number, text)
    if not ranked_only:
        for href, label in page.links:
            if _own_site(href, page_domain) and label and any(verify._contains(label, k) for k in kinds):
                add(name_of(label), href, 0, label)
    return list(found.values())


def ranked(page: Page) -> list[tuple[int, str, str]]:
    """The numbered entries of a page, by number: what a published ranking is made of."""
    seen: dict[int, tuple[int, str, str]] = {}
    for number, text, href in page.entries:
        if number and name_of(text) and number not in seen:
            seen[number] = (number, text, href)
    return [seen[n] for n in sorted(seen)]
