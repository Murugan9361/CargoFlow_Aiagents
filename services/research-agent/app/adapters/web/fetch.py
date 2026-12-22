"""Reads a company's public website.

The URLs come from a search engine, so they are untrusted. Every request, including every
redirect, is limited to http(s) on the standard ports and to public IP addresses. The
connection is made to the address that was checked, so a second DNS answer cannot redirect
it to MySQL, Redis or anything else on the private network.
"""
import asyncio
import ipaddress
import json
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.robotparser import RobotFileParser

import httpx

from app.timing import timed

USER_AGENT = "CargoFlowResearch/0.1"
MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
TIMEOUT_SECONDS = 8.0  # for each page, redirects included; the caller may set another from config
DEFAULT_PORTS = {"http": 80, "https": 443}
SUBPAGE_WORDS = (
    "contact", "about", "reach-us", "reach_us", "company", "profile", "admission", "enquiry", "enquiries", "inquiry",
    "get-in-touch", "write-to-us", "helpdesk",
)
MAX_SUBPAGES = 5  # contact, about, admissions and enquiry pages: a small limit, set by the caller from config
MAX_SITEMAP_BYTES = 400_000
CONTACT_WORDS = ("contact", "enquir", "inquiry", "admission", "reach-us", "get-in-touch")

Resolver = Callable[[str], Awaitable[list[str]]]


class FetchError(Exception):
    pass


class UnsafeURL(FetchError):
    pass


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
        self.links: list[str] = []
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
                self.links.append(href)

    def handle_endtag(self, tag) -> None:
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
            self.parts.append(data.strip())
            if self._in_title:
                self.title = f"{self.title} {data.strip()}".strip()


class SafeFetcher:
    def __init__(
        self,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
        max_subpages: int = MAX_SUBPAGES,
        page_pause: float = 0.0,
    ) -> None:
        self._resolve = resolver
        self._transport = transport
        self._timeout, self._max_subpages, self._page_pause = timeout, max_subpages, page_pause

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
        # A new client each time: pooled connections are keyed by IP, and two sites can share one.
        async with httpx.AsyncClient(
            transport=self._transport, trust_env=False, follow_redirects=False, timeout=self._timeout
        ) as client:
            request = client.build_request(
                "GET",
                url.copy_with(host=address),
                headers={"Host": host, "User-Agent": USER_AGENT, "Accept": "text/html,text/plain"},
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
                        continue
                    kind = headers.get("content-type", "")
                    decoded = httpx.Response(200, headers={"content-type": kind}, content=body).text
                    return str(url), status, kind.split(";")[0].strip().lower(), decoded
                raise FetchError("too many redirects")
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, UnicodeError) as exc:
            raise FetchError(type(exc).__name__) from None

    async def _robots(self, root: str) -> RobotFileParser:
        rules = RobotFileParser()
        try:
            _, status, _, body = await self.get(root + "robots.txt")
        except UnsafeURL:
            raise
        except FetchError:
            status, body = 0, ""
        rules.parse(body.splitlines() if status == 200 else [])
        return rules

    async def _page(self, url: str) -> tuple[Page, list[str]]:
        final, status, kind, body = await self.get(url)
        if status != 200:
            raise FetchError(f"website returned {status}")
        if kind != "text/html":
            raise FetchError("not a web page")
        reader = _Reader()
        reader.feed(body)
        page = Page(
            final, reader.text(), tuple(reader.emails), tuple(reader.phones), reader.title, reader.site_name,
            (*reader.finds, *structured_contacts(reader.jsonld)), datetime.now(UTC).isoformat(timespec="seconds"),
        )
        return page, reader.links

    async def _sitemap_pages(self, root: str, domain: str, rules: RobotFileParser, have: list[str]) -> list[str]:
        """Contact-like pages named in /sitemap.xml, when the home page's own links did not lead to enough."""
        # The home page's own links come first. The sitemap is read only when they led to no contact page.
        if len(have) >= self._max_subpages or any(w in u.lower() for u in have for w in CONTACT_WORDS):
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
            path = url.lower().split("://", 1)[-1].partition("/")[2]
            if domain_of(url) == domain and any(w in path for w in SUBPAGE_WORDS) and rules.can_fetch(USER_AGENT, url):
                wanted.append(url)
        return wanted[: self._max_subpages]

    async def read_page(self, url: str) -> Page:
        """One more page of a site already known, such as a contact page a search found. Obeys robots.txt."""
        start = httpx.URL(url)
        rules = await self._robots(str(start.copy_with(path="/", query=None, fragment=None)))
        if not rules.can_fetch(USER_AGENT, url):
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
        if not rules.can_fetch(USER_AGENT, root):
            raise FetchError("robots.txt does not allow reading this site")
        home, links = await self._page(root)
        domain = domain_of(home.url)
        if not domain:
            raise FetchError("invalid URL")

        pages = [home]
        wanted: list[str] = []
        for link in links:
            try:
                target = str(httpx.URL(home.url).join(link).copy_with(fragment=None))
            except (httpx.InvalidURL, ValueError):
                continue
            path = httpx.URL(target).path.lower()
            if (
                domain_of(target) == domain
                and any(w in path for w in SUBPAGE_WORDS)
                and target not in wanted
                and target != home.url
                and rules.can_fetch(USER_AGENT, target)
            ):
                wanted.append(target)
        for target in await self._sitemap_pages(root, domain, rules, wanted):
            if target not in wanted:
                wanted.append(target)
        for target in wanted[: self._max_subpages]:
            if self._page_pause:
                await asyncio.sleep(self._page_pause)  # one visitor at a time on a site, with a short pause
            try:
                page, _ = await self._page(target)
            except FetchError:
                continue  # a broken subpage does not make the company unreal
            if domain_of(page.url) == domain:
                pages.append(page)
        return Site(domain=domain, pages=tuple(pages))
