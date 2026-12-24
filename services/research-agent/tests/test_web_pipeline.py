"""Fakes for a whole search run (search engine and websites), used by the other test modules, and the SearXNG adapter.

The logistics-only run that asked a model to describe each website was removed with the place and industry lists; a
run now always has a request (a kind of organisation and a place), and those runs are tested in test_general_search,
test_original_data, test_large_runs and test_worldwide.
"""
import httpx
import pytest
from conftest import new_run
from sqlalchemy import select
from web_helpers import no_network, site, web_settings  # noqa: F401

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app import models as m
from app.adapters import ProviderAccessError, QuotaExhausted
from app.adapters.web.fetch import FetchError, NotPublic
from app.adapters.web.search import SearXNGSearch
from app.services import web_pipeline


class FakeSearch:
    """A search engine in tests only. `by_query` answers a query that contains the given words; `urls` answers the rest."""

    def __init__(self, urls=(), error=None, by_query=None):
        self.urls, self.error, self.calls = list(urls), error, 0
        self.by_query = dict(by_query or {})
        self.queries: list[str] = []

    async def search(self, query, page):
        self.calls += 1
        self.queries.append(query)
        if self.error:
            raise self.error
        for words, urls in self.by_query.items():
            if words.casefold() in query.casefold():
                return list(urls) if page == 0 else []
        return self.urls


class FakeWeb:
    """Websites in tests only: whole sites by domain, and single pages (lists, rankings, articles) by address."""

    def __init__(self, *sites, pages=None, private=()):
        self.sites = {s.domain: s for s in sites}
        self.pages = dict(pages or {})
        self.private = set(private)
        self.visited: list[str] = []
        self.read: list[str] = []

    async def read_site(self, url):
        domain = httpx.URL(url).host.removeprefix("www.")
        self.visited.append(domain)
        if domain in self.private:
            raise NotPublic("the page asks for a login")
        if domain not in self.sites:
            raise FetchError("domain does not resolve")
        return self.sites[domain]

    async def read_page(self, url):
        self.read.append(url)
        if httpx.URL(url).host.removeprefix("www.") in self.private:
            raise NotPublic("the page asks for a login")
        if url in self.pages:
            return self.pages[url]
        raise FetchError("page not found")


class FakeAI:
    """Kept so older call sites still pass something where the removed extractor went. Nothing calls it."""

    def __init__(self, *args, **kwargs):
        self.calls = 0


@pytest.fixture
def run_web(engine, session, redis, prefix):
    async def go(search, web, ai=None, city="Chennai", brief=None, contact_model=None, **settings) -> m.ResearchRun:
        run_id = new_run(session)
        run = session.get_one(m.ResearchRun, run_id)
        run.adapter_mode = "web"
        if brief is not None:
            run.query = brief.model_dump(exclude_defaults=True) | {"city": city}
        session.commit()
        await web_pipeline.execute_web_run(
            engine, run_id, web_settings(**settings), city, redis, search, web, ai, prefix=prefix, brief=brief,
            contact_model=contact_model,
        )
        session.expire_all()
        return session.get_one(m.ResearchRun, run_id)

    return go


def rows(session):
    return session.scalars(select(m.CompanyFound).order_by(m.CompanyFound.id)).all()


def statuses(session):
    return session.scalars(select(m.ResearchResult.status).order_by(m.ResearchResult.id)).all()


async def test_a_run_without_a_request_searches_nothing_and_fails_plainly(run_web, session) -> None:
    search = FakeSearch(["https://kaverifreight.in/"])
    run = await run_web(search, FakeWeb(site()))
    assert run.status == "failed" and "what to look for" in run.alert
    assert search.calls == 0 and rows(session) == []


def client(status=200, body=None, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def searxng(**kwargs):
    return SearXNGSearch("http://searxng.test:8080", client(**kwargs))


async def test_searxng_returns_urls_only() -> None:
    seen = []
    body = {"results": [{"url": "https://a.in/", "title": "A", "content": "snippet"}, {"title": "no url"}], "unresponsive_engines": []}
    assert await searxng(body=body, seen=seen).search("freight Chennai", 1) == ["https://a.in/"]
    (request,) = seen
    assert request.url.host == "searxng.test" and request.url.path == "/search"
    assert dict(request.url.params) == {"q": "freight Chennai", "format": "json", "pageno": "2"}
    assert "authorization" not in request.headers


@pytest.mark.parametrize("status,error", [(403, ProviderAccessError), (429, QuotaExhausted), (500, RetryableAdapterError), (400, AdapterError)])
async def test_searxng_errors(status, error) -> None:
    with pytest.raises(error):
        await searxng(status=status, body={}).search("q", 0)


async def test_blocked_search_engines_are_an_error_not_an_empty_city() -> None:
    body = {"results": [], "unresponsive_engines": [["duckduckgo", "CAPTCHA"]]}
    with pytest.raises(AdapterError, match="duckduckgo CAPTCHA"):
        await searxng(body=body).search("q", 0)


async def test_no_results_with_working_engines_is_just_no_results() -> None:
    assert await searxng(body={"results": [], "unresponsive_engines": []}).search("q", 0) == []


async def test_searxng_not_running_is_explained() -> None:
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    search = SearXNGSearch("http://searxng.test:8080", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(ProviderAccessError, match="container is running"):
        await search.search("q", 0)
