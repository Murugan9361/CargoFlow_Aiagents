"""The website reader only ever talks to public web servers."""
import httpx
import pytest
from web_helpers import no_network  # noqa: F401

from app.adapters.web import fetch
from app.adapters.web.fetch import FetchError, SafeFetcher, UnsafeURL

PUBLIC = "93.184.216.34"


def resolver(table):
    async def resolve(host: str) -> list[str]:
        if host not in table:
            raise OSError("unknown host")
        return table[host]

    return resolve


def fetcher(routes, hosts=None, seen=None) -> SafeFetcher:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        key = f"{request.headers['host']}{request.url.path}"
        status, headers, body = routes.get(key, (404, {}, ""))
        return httpx.Response(status, headers={"content-type": "text/html", **headers}, text=body)

    return SafeFetcher(resolver(hosts or {"kaveri.in": [PUBLIC]}), httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.18.0.3", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
     "::1", "fe80::1", "fd00::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "not-an-ip"],
)
def test_internal_addresses_are_not_public(address) -> None:
    assert not fetch.is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:4700:4700::1111"])
def test_internet_addresses_are_public(address) -> None:
    assert fetch.is_public(address)


@pytest.mark.parametrize(
    "url,hosts",
    [
        ("http://localhost/", {"localhost": ["127.0.0.1"]}),
        ("http://mysql/", {"mysql": ["172.18.0.2"]}),
        ("http://redis/", {"redis": ["172.18.0.3"]}),
        ("http://sneaky.in/", {"sneaky.in": ["169.254.169.254"]}),
        ("http://mixed.in/", {"mixed.in": [PUBLIC, "10.0.0.1"]}),
        ("http://127.0.0.1/", {}),
        ("http://[::1]/", {}),
        ("http://kaveri.in:3306/", None),
        ("http://kaveri.in:6379/", None),
        ("http://user:pass@kaveri.in/", None),
        ("file:///etc/passwd", None),
        ("ftp://kaveri.in/", None),
    ],
)
async def test_unsafe_urls_are_refused_before_any_request(url, hosts) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(FetchError):
        await fetcher({}, hosts, seen).get(url)
    assert seen == []


@pytest.mark.parametrize("target", ["http://mysql/", "http://127.0.0.1:8000/", "file:///etc/passwd", "http://169.254.169.254/"])
async def test_a_redirect_to_an_internal_address_is_refused(target) -> None:
    seen: list[httpx.Request] = []
    f = fetcher({"kaveri.in/": (302, {"location": target}, "")}, {"kaveri.in": [PUBLIC], "mysql": ["172.18.0.2"]}, seen)
    with pytest.raises(FetchError):
        await f.get("https://kaveri.in/")
    assert len(seen) == 1


async def test_the_connection_is_made_to_the_address_that_was_checked() -> None:
    seen: list[httpx.Request] = []
    await fetcher({"kaveri.in/": (200, {}, "hello")}, seen=seen).get("https://kaveri.in/")
    request = seen[0]
    assert request.url.host == PUBLIC
    assert request.headers["host"] == "kaveri.in"
    assert request.extensions["sni_hostname"] == "kaveri.in"


async def test_a_domain_that_does_not_exist_is_rejected() -> None:
    with pytest.raises(FetchError, match="does not resolve"):
        await fetcher({}).get("https://this-company-was-invented.in/")


async def test_redirect_loops_stop() -> None:
    with pytest.raises(FetchError, match="too many redirects"):
        await fetcher({"kaveri.in/": (302, {"location": "https://kaveri.in/"}, "")}).get("https://kaveri.in/")


async def test_huge_pages_are_refused(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", 100)
    with pytest.raises(FetchError, match="too large"):
        await fetcher({"kaveri.in/": (200, {}, "x" * 500)}).get("https://kaveri.in/")


async def test_a_dead_website_is_rejected() -> None:
    with pytest.raises(FetchError, match="404"):
        await fetcher({}).read_site("https://kaveri.in/")


async def test_a_file_that_is_not_a_web_page_is_rejected() -> None:
    f = fetcher({"kaveri.in/": (200, {"content-type": "application/pdf"}, "%PDF")})
    with pytest.raises(FetchError, match="not a web page"):
        await f.read_site("https://kaveri.in/")


async def test_robots_txt_is_respected() -> None:
    seen: list[httpx.Request] = []
    f = fetcher({"kaveri.in/robots.txt": (200, {"content-type": "text/plain"}, "User-agent: *\nDisallow: /"),
                 "kaveri.in/": (200, {}, "hello")}, seen=seen)
    with pytest.raises(FetchError, match="robots.txt"):
        await f.read_site("https://kaveri.in/")
    assert [r.url.path for r in seen] == ["/robots.txt"]


async def test_home_about_and_contact_pages_are_read_and_nothing_else() -> None:
    home = """<h1>Kaveri Freight</h1><script>var hidden = "Invented Corp"</script>
      <a href="/about-us">About</a> <a href="/contact">Contact</a> <a href="/blog/post">Blog</a>
      <a href="https://other-site.in/contact">Partner</a>"""
    seen: list[httpx.Request] = []
    f = fetcher({
        "kaveri.in/": (200, {}, home),
        "kaveri.in/about-us": (200, {}, "Since 1998 in Chennai"),
        "kaveri.in/contact": (200, {}, 'Email <a href="mailto:info@kaveri.in">us</a> <a href="tel:+914423456789">call</a>'),
    }, seen=seen)
    site = await f.read_site("https://kaveri.in/some/search/result?x=1")
    assert site.domain == "kaveri.in"
    assert [p.url for p in site.pages] == ["https://kaveri.in/", "https://kaveri.in/about-us", "https://kaveri.in/contact"]
    assert "Invented Corp" not in site.pages[0].text
    assert site.pages[2].emails == ("info@kaveri.in",) and site.pages[2].phones == ("+914423456789",)
    assert {r.url.path for r in seen} == {"/robots.txt", "/", "/about-us", "/contact"}
