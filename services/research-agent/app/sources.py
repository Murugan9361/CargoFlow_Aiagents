"""What kind of source a web page is, and whether it may be read at all.

Primary: the organisation's own website, or a public body's (government, regulator, registry, school or
university address). A value read there is accepted.
Secondary: directories, aggregators, encyclopaedias, news and blogs. They may lead to an organisation, but a
value read there is kept only as "secondary source, unconfirmed" until a primary source shows the same.
Never fetched: social networks, people-search sites and marketplaces whose terms do not allow automated
reading. The lists are in sources.json and can be extended from the environment; nothing is fetched from them.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import geo

PRIMARY, SECONDARY = "primary", "secondary"
UNCONFIRMED = "secondary source, unconfirmed"
NOT_FOUND = "Not found on a public source"

_DATA = Path(__file__).with_name("sources.json")
_extra_secondary: tuple[str, ...] = ()
_extra_never: tuple[str, ...] = ()
_extra_publishers: tuple[str, ...] = ()


@lru_cache
def _lists() -> dict[str, Any]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def configure(*, secondary: tuple[str, ...] = (), never_fetch: tuple[str, ...] = (), publishers: tuple[str, ...] = ()) -> None:
    """Additions from the environment (WEB_BLOCKED_DOMAINS, WEB_NEVER_FETCH_DOMAINS, WEB_RANKING_PUBLISHERS)."""
    global _extra_secondary, _extra_never, _extra_publishers
    _extra_secondary = tuple(d.lower() for d in secondary)
    _extra_never = tuple(d.lower() for d in never_fetch)
    _extra_publishers = tuple(d.lower() for d in publishers)


def _within(domain: str, listed: tuple[str, ...] | list[str]) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in listed)


def never_fetch(domain: str | None) -> bool:
    """A site this service does not read at all: a social network, a people-search site, a search engine or a
    marketplace or directory whose terms do not allow automated reading."""
    domain = (domain or "").lower()
    if not domain:
        return False
    lists = _lists()
    if _within(domain, lists["never_fetch"]) or _within(domain, _extra_never):
        return True
    labels = domain.split(".")
    return any(label in lists["never_fetch_names"] for label in labels[:-1])


def listed_secondary(domain: str | None) -> bool:
    """Known to list or write about organisations: never an organisation's own website."""
    domain = (domain or "").lower()
    return bool(domain) and (_within(domain, _lists()["secondary"]) or _within(domain, _extra_secondary))


def is_own_site_candidate(domain: str | None) -> bool:
    """Could this web address be an organisation's own? Anything but a site that is never read or a known listing site."""
    domain = (domain or "").lower()
    return bool(domain) and "." in domain and not never_fetch(domain) and not listed_secondary(domain)


def kind_of(domain: str | None, own_domain: str | None = None) -> str:
    """primary or secondary, for a value read on `domain` about the organisation whose website is `own_domain`."""
    domain, own = (domain or "").lower(), (own_domain or "").lower()
    if own and (domain == own or domain.endswith("." + own) or own.endswith("." + domain)):
        return PRIMARY
    return PRIMARY if geo.is_public_body(domain) else SECONDARY


def ranking_authority(domain: str | None, title: str = "") -> str | None:
    """Who is behind a ranking page, if it is a kind this service accepts: "government", "accreditation body" or
    "ranking publisher". None for anyone else: a blog's "top 10" is not a ranking."""
    domain = (domain or "").lower()
    if not domain or never_fetch(domain):
        return None
    if geo.is_public_body(domain):
        return "government"
    lists = _lists()
    if _within(domain, lists["ranking_publishers"]) or _within(domain, _extra_publishers):
        return "ranking publisher"
    if listed_secondary(domain):
        return None
    # An accreditation body or regulator says so in its own name. Words any business may carry ("agency", "board")
    # count only on an address kept for non-commercial bodies.
    site = re.split(r"\s[|\-–—:]\s", title or "")[-1].casefold()
    labels = domain.split(".")
    name = " ".join(labels[:-1])

    def named(words: list[str]) -> bool:
        return any(word in name for word in words) or any(re.search(rf"\b{re.escape(word)}", site) for word in words)

    non_commercial = labels[-1] in ("org", "int") or (len(labels) > 2 and labels[-2] in ("org", "or", "ngo"))
    if named(lists["accreditation_words"]) or (non_commercial and named(lists["public_interest_words"])):
        return "accreditation body"
    return None
