"""Reads public web pages, politely.

The URLs come from a search engine, so they are untrusted. Every request, including every
redirect, is limited to http(s) on the standard ports and to public IP addresses. The
connection is made to the address that was checked, so a second DNS answer cannot redirect
it to MySQL, Redis or anything else on the private network.

What is never read: a site whose terms do not allow automated reading (app/sources.json), a page
robots.txt disallows, and a page behind a login, a paywall or a form. Only GET is ever sent: no form
is filled in and nothing is logged into. Every request names this service in its User-Agent, and two
requests to the same site are spaced out (config, and the site's own Crawl-delay when it sets one).
"""
import asyncio
import ipaddress
import json
import re
import socket
import time
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from urllib.robotparser import RobotFileParser

import httpx

from app import sources
from app.timing import timed

USER_AGENT = "CargoFlowResearchBot/1.0 (organisation contact research; honours robots.txt)"
MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
TIMEOUT_SECONDS = 8.0  # for each page, redirects included; the caller may set another from config
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_SUBPAGES = 5  # contact, about, admissions and enquiry pages: a small limit, set by the caller from config
MAX_SITEMAP_BYTES = 400_000
MAX_CRAWL_DELAY = 5.0  # a site that asks for a longer wait between requests gets its home page read and no more
MAX_ENTRIES = 600  # list items and table rows kept from one page
LOGIN_WALL_TEXT = 600  # a page with a password box and less text than this is a login wall, not a public page

Resolver = Callable[[str], Awaitable[list[str]]]


@lru_cache
def _page_words() -> dict[str, tuple[str, ...]]:
    data = json.loads(Path(__file__).with_name("page_words.json").read_text(encoding="utf-8"))
    return {k: tuple(_flat(w) for w in v) for k, v in data.items() if not k.startswith("_")}


def _flat(text: str) -> str:
    """Lower case, without accents, with spaces and underscores as hyphens: how a link is compared with a word."""
    text = unicodedata.normalize("NFKD", unquote(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[\s_]+", "-", text.strip())


def is_contact_link(href: str, text: str = "", *, contact_only: bool = False) -> bool:
    """Does this link lead to a contact, about or enquiry page? Read from its address and its visible words, in
    whichever language the site is written."""
    words = _page_words()
    wanted = words["contact"] if contact_only else (*words["contact"], *words["about"])
    path = _flat(href.split("://", 1)[-1].partition("/")[2])
    label = _flat(text)[:60]
    for word in wanted:
        if word.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", path) or label == word or label.startswith(word + "-"):
                return True
        elif word in path or word in label:
            return True
    return False


def _is_login_path(path: str) -> bool:
    """Is this the address of a sign-in page ("/login", "/accounts/signin", "/anmelden")?"""
    flat = _flat(path)
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", flat) for w in _page_words()["login_paths"])


def agent_token(user_agent: str) -> str:
    """The name robots.txt rules are matched against: the product name at the start of the User-Agent."""
    return re.split(r"[/\s]", user_agent.strip(), maxsplit=1)[0] or "*"


class FetchError(Exception):
    pass


class UnsafeURL(FetchError):
    pass


class NotPublic(FetchError):
    """The page is behind a login, a paywall or a form, or its site does not allow automated reading."""


@dataclass(frozen=True)
class Page:
    url: str
    text: str
    emails: tuple[str, ...] = ()  # from mailto: links
    phones: tuple[str, ...] = ()  # from tel: links
    title: str = ""
    site_name: str = ""  # <meta property="og:site_name">
    # Contacts the page shows without a plain mailto: or tel: link: (kind, value, method, exact snippet).
    finds: tuple[tuple[str, str, str, str], ...] = ()
    fetched_at: str = ""
    links: tuple[tuple[str, str], ...] = ()  # (absolute address, visible text) of the page's links
    lang: str = ""  # <html lang="...">
    published: str = ""  # the date the page gives for itself (metadata or <time>), as written
    # Items of the page's lists and table rows: (number in an ordered list or a leading "12.", else 0; text; link).
    entries: tuple[tuple[int, str, str], ...] = ()
    # What the page declares in schema.org data: ("name" | "street" | "locality" | "region" | "postcode" |
    # "country" | "lat" | "lon", value).
    declared: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Site:
    domain: str
    pages: tuple[Page, ...]


def domain_of(url: str) -> str | None:
    try:
        host = httpx.URL(url).host
    except (httpx.InvalidURL, ValueError):
        return None
    return host.lower().rstrip(".").removeprefix("www.") or None


async def system_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is not None:
            return is_public(str(embedded))
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def decode_cfemail(encoded: str) -> str | None:
    """Cloudflare's email protection: the address a visitor sees, hidden in a hex string on the page."""
    try:
        raw = bytes.fromhex(encoded.strip())
        key = raw[0]
        address = bytes(b ^ key for b in raw[1:]).decode("utf-8")
    except (ValueError, IndexError, UnicodeDecodeError):
        return None
    return address if re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", address) else None


_DECLARED_KEYS = {
    "streetAddress": "street", "addressLocality": "locality", "addressRegion": "region", "postalCode": "postcode",
    "addressCountry": "country", "latitude": "lat", "longitude": "lon",
}
_DATE_KEYS = ("dateModified", "datePublished")


def structured_facts(blocks: list[str]) -> tuple[list[tuple[str, str]], str, bool]:
    """(what a page declares about its organisation's address and position, the date it gives for itself, whether
    it says it is not free to read), from schema.org JSON-LD."""
    out: list[tuple[str, str]] = []
    dates: dict[str, str] = {}
    paid = False

    def walk(node: object, depth: int = 0) -> None:
        nonlocal paid
        if depth > 8:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if isinstance(node.get("name"), str) and any(isinstance(k, str) and k not in ("WebSite", "WebPage", "BreadcrumbList", "ListItem", "ImageObject", "Person", "Country") for k in kinds):
                out.append(("name", " ".join(node["name"].split())[:200]))
            if str(node.get("isAccessibleForFree", "")).strip().lower() == "false":
                paid = True
            for key, value in node.items():
                if key in _DECLARED_KEYS and isinstance(value, str | int | float) and not isinstance(value, bool):
                    out.append((_DECLARED_KEYS[key], " ".join(str(value).split())[:200]))
                elif key == "addressCountry" and isinstance(value, dict) and isinstance(value.get("name"), str):
                    out.append(("country", value["name"].strip()[:80]))
                elif key in _DATE_KEYS and isinstance(value, str) and key not in dates:
                    dates[key] = value.strip()[:40]
                else:
                    walk(value, depth + 1)

    for block in blocks:
        try:
            walk(json.loads(block))
        except ValueError:
            continue
    date = next((dates[k] for k in _DATE_KEYS if k in dates), "")
    return list(dict.fromkeys(out)), date, paid


def structured_contacts(blocks: list[str]) -> list[tuple[str, str, str, str]]:
    """Emails and phone numbers a page declares in schema.org JSON-LD (email, telephone, contactPoint)."""
    out: list[tuple[str, str, str, str]] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key in ("email", "telephone", "faxNumber") and isinstance(value, str) and key != "faxNumber":
                    kind = "email" if key == "email" else "phone"
                    cleaned = re.sub(r"^(mailto:|tel:)", "", value.strip(), flags=re.I)
                    out.append((kind, cleaned, "structured data", f'"{key}": "{value.strip()}"'[:200]))
                else:
                    walk(value)

    for block in blocks:
        try:
            walk(json.loads(block))
        except ValueError:
            continue
    return out


class _Reader(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}
    # Text on either side of these is not part of the same sentence.
    BLOCK = {
        "address", "article", "aside", "blockquote", "div", "dd", "dt", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "li", "main", "nav", "ol", "p", "section", "table", "td", "th", "title", "tr", "ul",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._link: list[str] | None = None  # [href, text] of the link being read
        self.lang = ""
        self.published = ""
        self.password_box = False
        self.entries: list[tuple[int, str, str]] = []
        self._lists: list[list[int]] = []  # [is ordered, next number] for each open <ol>/<ul>
        self._entry: dict | None = None  # the list item, table row or heading being read
        self.emails: list[str] = []
        self.phones: list[str] = []
        self._skipping = 0
        self.title = ""
        self.site_name = ""
        self._in_title = False
        self.finds: list[tuple[str, str, str, str]] = []
        self._ld = False
        self.jsonld: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        fields = dict(attrs)
        if tag == "script" and "ld+json" in (fields.get("type") or "").lower():
            self._ld = True
            self.jsonld.append("")
        if tag == "html" and not self.lang:
            self.lang = (fields.get("lang") or "").strip()[:16]
        if tag == "input" and (fields.get("type") or "").lower() == "password":
            self.password_box = True
        if tag == "meta" and not self.published:
            name = (fields.get("property") or fields.get("name") or fields.get("itemprop") or "").lower()
            if name in ("article:modified_time", "article:published_time", "datemodified", "datepublished", "date",
                        "last-modified", "dc.date", "dcterms.modified", "dcterms.date"):
                self.published = (fields.get("content") or "").strip()[:40]
        if tag == "time" and not self.published and fields.get("datetime"):
            self.published = fields["datetime"].strip()[:40]
        if tag in ("ol", "ul"):
            start = fields.get("start") or "1"
            self._lists.append([tag == "ol", int(start) if start.isdecimal() else 1])
        if tag in ("li", "tr", "h2", "h3", "h4") and self._entry is None and not self._skipping:
            number = 0
            if tag == "li" and self._lists and self._lists[-1][0]:
                number = self._lists[-1][1]
                self._lists[-1][1] += 1
            self._entry = {"tag": tag, "number": number, "parts": [], "href": ""}
        if encoded := (fields.get("data-cfemail") or "").strip():
            if (address := decode_cfemail(encoded)) is not None:
                self.finds.append(("email", address, "decoded", f'data-cfemail="{encoded}"'))
        if tag in self.SKIP:
            self._skipping += 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "title":
            self._in_title = True
        if tag == "meta" and (dict(attrs).get("property") or "").lower() == "og:site_name":
            self.site_name = (dict(attrs).get("content") or "").strip()
        if tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            lowered = href.lower()
            if "/cdn-cgi/l/email-protection#" in lowered:
                encoded = href.rsplit("#", 1)[1]
                if (address := decode_cfemail(encoded)) is not None:
                    self.finds.append(("email", address, "decoded", href[-120:]))
            elif lowered.startswith("mailto:"):
                self.emails.append(href[7:].split("?")[0])
            elif lowered.startswith("tel:"):
                self.phones.append(href[4:])
            elif href:
                self._link = [href, ""]
                if self._entry is not None and not self._entry["href"] and not lowered.startswith(("#", "javascript:")):
                    self._entry["href"] = href

    def handle_endtag(self, tag) -> None:
        if tag == "a" and self._link is not None:
            self.links.append((self._link[0], " ".join(self._link[1].split())[:120]))
            self._link = None
        if tag in ("ol", "ul") and self._lists:
            self._lists.pop()
        if self._entry is not None and tag == self._entry["tag"]:
            text = " ".join(" ".join(self._entry["parts"]).split())
            number = self._entry["number"]
            if not number and (m := re.match(r"^(?:#|no\.?\s*|rank\s*)?(\d{1,4})\s*[.):\-–—]?\s+(?=\S)", text, re.I)):
                number, text = int(m.group(1)), text[m.end():]
            if 2 <= len(text) <= 400 and len(self.entries) < MAX_ENTRIES:
                self.entries.append((number if 0 < number < 10000 else 0, text, self._entry["href"]))
            self._entry = None
        if tag == "script":
            self._ld = False
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skipping:
            self._skipping -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def text(self) -> str:
        return re.sub(r"\s*\n\s*", "\n", " ".join(self.parts)).strip()

    def handle_data(self, data) -> None:
        if self._ld and self.jsonld:
            self.jsonld[-1] += data
        if not self._skipping and data.strip():
            if self._link is not None:
                self._link[1] += " " + data.strip()
            if self._entry is not None:
                self._entry["parts"].append(data.strip())
            self.parts.append(data.strip())
            if self._in_title:
                self.title = f"{self.title} {data.strip()}".strip()


class Pacer:
    """Spaces out requests to the same site, however many organisations are being read at once."""

    def __init__(self, interval: float = 0.0, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.interval, self._clock, self._sleep = interval, clock, sleep
        self._next: dict[str, float] = {}
        self.waits: list[tuple[str, float]] = []  # (site, seconds waited): what a test reads

    async def wait(self, host: str, interval: float | None = None) -> None:
        gap = self.interval if interval is None else max(self.interval, interval)
        if gap <= 0:
            return
        now = self._clock()
        due = self._next.get(host, 0.0)
        start = max(now, due)
        self._next[host] = start + gap  # reserved before sleeping, so two readers never share a slot
        if start > now:
            self.waits.append((host, round(start - now, 3)))
            await self._sleep(start - now)


class SafeFetcher:
    def __init__(
        self,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
        max_subpages: int = MAX_SUBPAGES,
        page_pause: float = 0.0,
        user_agent: str = USER_AGENT,
        pacer: Pacer | None = None,
    ) -> None:
        self._resolve = resolver
        self._transport = transport
        self._timeout, self._max_subpages, self._page_pause = timeout, max_subpages, page_pause
        self.user_agent = user_agent or USER_AGENT
        self._token = agent_token(self.user_agent)
        self._pacer = pacer or Pacer(page_pause)
        self._rules: dict[str, RobotFileParser] = {}  # robots.txt of each site, read once

    async def _checked_address(self, url: httpx.URL) -> str:
        if url.scheme not in DEFAULT_PORTS:
            raise UnsafeURL(f"scheme {url.scheme!r} is not allowed")
        if url.userinfo:
            raise UnsafeURL("URLs with credentials are not allowed")
        if url.port not in (None, DEFAULT_PORTS[url.scheme]):
            raise UnsafeURL(f"port {url.port} is not allowed")
        host = url.host
        if not host:
            raise UnsafeURL("URL has no host")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise UnsafeURL("company websites must use a domain name")
        try:
            addresses = await self._resolve(host)
        except OSError:
            raise FetchError("domain does not resolve") from None
        if not addresses:
            raise FetchError("domain does not resolve")
        if not all(is_public(a) for a in addresses):
            raise UnsafeURL("domain resolves to a non-public address")
        return addresses[0]

    async def _get_once(self, url: httpx.URL) -> tuple[int, httpx.Headers, bytes]:
        address = await self._checked_address(url)
        host = url.raw_host.decode("ascii")
        if sources.never_fetch(host.removeprefix("www.")):
            raise NotPublic("this site is not read: its terms do not allow automated reading")
        rules = self._rules.get(f"{url.scheme}://{host}/")
        delay = rules.crawl_delay(self._token) if rules is not None else None
        await self._pacer.wait(host, float(delay) if delay else None)
        # A new client each time: pooled connections are keyed by IP, and two sites can share one.
        async with httpx.AsyncClient(
            transport=self._transport, trust_env=False, follow_redirects=False, timeout=self._timeout
        ) as client:
            request = client.build_request(
                "GET",
                url.copy_with(host=address),
                headers={"Host": host, "User-Agent": self.user_agent, "Accept": "text/html,text/plain"},
                extensions={"sni_hostname": host},
            )
            response = await client.send(request, stream=True)
            try:
                body = bytearray()
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise FetchError("page is too large")
                return response.status_code, response.headers, bytes(body)
            finally:
                await response.aclose()

    async def get(self, raw_url: str) -> tuple[str, int, str, str]:
        """(final url, status, content type, decoded body), following checked redirects."""
        try:
            url = httpx.URL(raw_url)
            async with asyncio.timeout(self._timeout):
                for _ in range(MAX_REDIRECTS + 1):
                    try:
                        status, headers, body = await self._get_once(url)
                    except httpx.TransportError:  # one more try: small sites often drop a connection
                        status, headers, body = await self._get_once(url)
                    if status in (301, 302, 303, 307, 308) and "location" in headers:
                        url = url.join(headers["location"])
                        if _is_login_path(url.path):  # sent to a sign-in page: what was asked for is not public
                            raise NotPublic("the page is behind a login")
                        continue
                    if status in (401, 402, 403, 407, 451):
                        raise NotPublic("the page needs a login or payment, or refuses automated reading")
                    kind = headers.get("content-type", "")
                    decoded = httpx.Response(200, headers={"content-type": kind}, content=body).text
                    return str(url), status, kind.split(";")[0].strip().lower(), decoded
                raise FetchError("too many redirects")
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, UnicodeError) as exc:
            raise FetchError(type(exc).__name__) from None

    async def _robots(self, root: str) -> RobotFileParser:
        if root in self._rules:
            return self._rules[root]
        rules = RobotFileParser()
        try:
            _, status, _, body = await self.get(root + "robots.txt")
        except (UnsafeURL, NotPublic):
            raise
        except FetchError:
            status, body = 0, ""
        rules.parse(body.splitlines() if status == 200 else [])
        self._rules[root] = rules
        return rules

    def _allowed(self, rules: RobotFileParser, url: str) -> bool:
        return rules.can_fetch(self._token, url)

    async def _page(self, url: str) -> tuple[Page, list[str]]:
        final, status, kind, body = await self.get(url)
        if status != 200:
            raise FetchError(f"website returned {status}")
        if kind != "text/html":
            raise FetchError("not a web page")
        words = _page_words()
        if final != url and _is_login_path(httpx.URL(final).path):
            raise NotPublic("the page is behind a login")
        reader = _Reader()
        reader.feed(body)
        text = reader.text()
        declared, declared_date, paid = structured_facts(reader.jsonld)
        if paid:
            raise NotPublic("the page is behind a paywall")
        if reader.password_box and len(text) < LOGIN_WALL_TEXT:
            raise NotPublic("the page is behind a login")
        lowered = _flat(text[:4000])  # the phrases are kept in the same flattened form
        if len(text) < 2500 and any(phrase in lowered for phrase in words["paywall_phrases"]):
            raise NotPublic("the page is behind a login or a paywall")
        links: list[tuple[str, str]] = []
        for href, label in reader.links:
            try:
                links.append((str(httpx.URL(final).join(href).copy_with(fragment=None)), label))
            except (httpx.InvalidURL, ValueError):
                continue
        entries = []
        for number, entry_text, href in reader.entries:
            try:
                target = str(httpx.URL(final).join(href).copy_with(fragment=None)) if href else ""
            except (httpx.InvalidURL, ValueError):
                target = ""
            entries.append((number, entry_text, target))
        page = Page(
            final, text, tuple(reader.emails), tuple(reader.phones), reader.title, reader.site_name,
            (*reader.finds, *structured_contacts(reader.jsonld)), datetime.now(UTC).isoformat(timespec="seconds"),
            links=tuple(dict.fromkeys(links)), lang=reader.lang, published=reader.published or declared_date,
            entries=tuple(entries), declared=tuple(declared),
        )
        return page, [href for href, _ in links]

    async def _sitemap_pages(self, root: str, domain: str, rules: RobotFileParser, have: list[str]) -> list[str]:
        """Contact-like pages named in /sitemap.xml, when the home page's own links did not lead to enough."""
        # The home page's own links come first. The sitemap is read only when they led to no contact page.
        if len(have) >= self._max_subpages or any(is_contact_link(u, contact_only=True) for u in have):
            return []
        try:
            _, status, _, body = await self.get(root + "sitemap.xml")
        except FetchError:
            return []
        if status != 200 or len(body) > MAX_SITEMAP_BYTES:
            return []
        urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
        wanted = []
        for url in urls:
            if domain_of(url) == domain and is_contact_link(url) and self._allowed(rules, url):
                wanted.append(url)
        return wanted[: self._max_subpages]

    async def read_page(self, url: str) -> Page:
        """One more page of a site already known, such as a contact page a search found. Obeys robots.txt."""
        start = httpx.URL(url)
        rules = await self._robots(str(start.copy_with(path="/", query=None, fragment=None)))
        if not self._allowed(rules, url):
            raise FetchError("robots.txt does not allow reading this page")
        page, _ = await self._page(url)
        return page

    async def read_site(self, url: str) -> Site:
        with timed("site.read", domain=httpx.URL(url).host) as t:
            site = await self._read_site(url)
            t.n = len(site.pages)
            return site

    async def _read_site(self, url: str) -> Site:
        """The home page plus up to three About/Contact pages on the same domain."""
        try:
            start = httpx.URL(url)
            root = str(start.copy_with(path="/", query=None, fragment=None))
        except (httpx.InvalidURL, ValueError):
            raise FetchError("invalid URL") from None
        rules = await self._robots(root)
        if not self._allowed(rules, root):
            raise FetchError("robots.txt does not allow reading this site")
        home, _ = await self._page(root)
        domain = domain_of(home.url)
        if not domain:
            raise FetchError("invalid URL")

        pages = [home]
        delay = rules.crawl_delay(self._token)
        if delay and float(delay) > MAX_CRAWL_DELAY:
            return Site(domain=domain, pages=tuple(pages))  # the site asks for long waits: one page and no more
        # Contact pages first, then about pages: a link is read by its address and by its words, in any language.
        wanted: list[str] = []
        for contact_only in (True, False):
            for target, label in home.links:
                if (
                    domain_of(target) == domain
                    and is_contact_link(target, label, contact_only=contact_only)
                    and target not in wanted
                    and target.rstrip("/") != home.url.rstrip("/")
                    and self._allowed(rules, target)
                ):
                    wanted.append(target)
        for target in await self._sitemap_pages(root, domain, rules, wanted):
            if target not in wanted:
                wanted.append(target)
        chosen = wanted[: self._max_subpages]
        position = {target: i for i, (target, _) in reversed(list(enumerate(home.links)))}
        chosen.sort(key=lambda target: position.get(target, len(home.links)))  # read in the order the site links them
        for target in chosen:
            try:
                page, _ = await self._page(target)
            except FetchError:
                continue  # a broken subpage does not make the company unreal
            if domain_of(page.url) == domain:
                pages.append(page)
        return Site(domain=domain, pages=tuple(pages))
