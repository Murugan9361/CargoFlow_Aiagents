"""Reads a company's public website.

The URLs come from a search engine, so they are untrusted. Every request, including every
redirect, is limited to http(s) on the standard ports and to public IP addresses. The
connection is made to the address that was checked, so a second DNS answer cannot redirect
it to MySQL, Redis or anything else on the private network.
"""
import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "CargoFlowResearch/0.1"
MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
TIMEOUT_SECONDS = 20.0
DEFAULT_PORTS = {"http": 80, "https": 443}
SUBPAGE_WORDS = ("contact", "about", "reach-us", "company", "profile")
MAX_SUBPAGES = 3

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

    def handle_starttag(self, tag, attrs) -> None:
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
            if lowered.startswith("mailto:"):
                self.emails.append(href[7:].split("?")[0])
            elif lowered.startswith("tel:"):
                self.phones.append(href[4:])
            elif href:
                self.links.append(href)

    def handle_endtag(self, tag) -> None:
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skipping:
            self._skipping -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def text(self) -> str:
        return re.sub(r"\s*\n\s*", "\n", " ".join(self.parts)).strip()

    def handle_data(self, data) -> None:
        if not self._skipping and data.strip():
            self.parts.append(data.strip())
            if self._in_title:
                self.title = f"{self.title} {data.strip()}".strip()


class SafeFetcher:
    def __init__(
        self,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._resolve = resolver
        self._transport = transport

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
            transport=self._transport, trust_env=False, follow_redirects=False, timeout=10.0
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
            async with asyncio.timeout(TIMEOUT_SECONDS):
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
            final, reader.text(), tuple(reader.emails), tuple(reader.phones), reader.title, reader.site_name
        )
        return page, reader.links

    async def read_site(self, url: str) -> Site:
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
        for target in wanted[:MAX_SUBPAGES]:
            try:
                page, _ = await self._page(target)
            except FetchError:
                continue  # a broken subpage does not make the company unreal
            if domain_of(page.url) == domain:
                pages.append(page)
        return Site(domain=domain, pages=tuple(pages))
