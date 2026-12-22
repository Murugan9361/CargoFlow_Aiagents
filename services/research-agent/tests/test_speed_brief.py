"""The speed brief: parallel search, a dead engine, streaming, time limit, stop, contacts, cache, handoff.
Everything is local: a fake SearXNG (httpx.MockTransport), fake websites, a fake model."""
import asyncio
import time

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from test_general_search import COLLEGE, HOSPITAL, general_run, org  # noqa: F401
from test_review_handoff import published, rig  # noqa: F401
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.adapters.web.cache import CachedFetcher
from app.adapters.web.fetch import Page, Site, decode_cfemail
from app.adapters.web.search import SearchStats, SearXNGSearch
from app.adapters.web.sources import SearchSource
from app.brief import SearchBrief
from app.config import WebSettings
from app.services import contacts, model_contacts, web_pipeline


# ---- a fake SearXNG ---------------------------------------------------------------------------------


def searx(handler, **kw) -> SearXNGSearch:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SearXNGSearch("http://searxng.test:8080", client, engines=("bing", "yahoo"), **kw)


def answer(urls, dead=()):
    return httpx.Response(
        200, json={"results": [{"url": u, "engines": ["bing"]} for u in urls], "unresponsive_engines": [[d, "timeout"] for d in dead]}
    )


async def test_a_dead_engine_does_not_block_the_others_and_is_shown_as_skipped() -> None:
    search = searx(lambda r: answer(["https://a.in/"], dead=["yahoo"]), failures_before_skip=2)
    assert await search.search("colleges chennai", 0) == ["https://a.in/"]
    await search.search("colleges chennai 2", 0)
    states = {s["engine"]: s["state"] for s in search.sources()}
    assert states["yahoo"] == "skipped" and states["bing"] == "answering"
    # and the next request no longer asks the skipped engine
    seen = []
    search._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: (seen.append(r.url.params["engines"]), answer(["https://b.in/"]))[1]))
    await search.search("third", 0)
    assert seen == ["bing"]


async def test_a_slow_engine_hits_the_timeout_and_is_asked_once_more_with_others() -> None:
    calls = []

    def handler(request):
        calls.append(request.url.params["engines"])
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow")
        return answer(["https://a.in/"])

    search = searx(handler, timeout=0.5)
    started = time.monotonic()
    assert await search.search("q", 0) == ["https://a.in/"]
    assert calls == ["bing,yahoo", "bing,yahoo"] or len(calls) == 2
    assert time.monotonic() - started < 2


class SlowSearch:
    def __init__(self, delay):
        self.delay, self.started = delay, []

    async def search(self, query, page):
        self.started.append(time.monotonic())
        await asyncio.sleep(self.delay)
        return [f"https://{query}.in/"]


async def test_query_variants_are_asked_in_parallel_so_time_is_about_the_slowest() -> None:
    search = SlowSearch(0.3)
    source = SearchSource(search, [(f"q{i}", 0) for i in range(4)], lambda *a: None, 10, concurrency=4)
    started = time.monotonic()
    urls = [c.url async for c in source.candidates(SearchBrief(what="colleges"), "Chennai", 10)]
    assert len(urls) == 4 and time.monotonic() - started < 0.8  # sequential would be 1.2 s


async def test_the_concurrency_limit_is_honoured() -> None:
    running, peak = 0, 0

    class Counting(SlowSearch):
        async def search(self, query, page):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return []

    source = SearchSource(Counting(0), [(f"q{i}", 0) for i in range(8)], lambda *a: None, 10, concurrency=2)
    [c async for c in source.candidates(SearchBrief(what="colleges"), "Chennai", 10)]
    assert peak == 2


# ---- streaming, time limit, stop ---------------------------------------------------------------------


class Staggered(FakeSearch):
    """First query answers at once, the next only after a while."""

    async def search(self, query, page):
        self.calls += 1
        if self.calls > 1:
            await asyncio.sleep(1.5)
            return []
        return self.urls


async def test_the_first_row_is_saved_before_discover_has_finished(general_run, monkeypatch) -> None:
    stamps = {}
    save = web_pipeline._save
    monkeypatch.setattr(web_pipeline, "_save", lambda *a: (stamps.setdefault("first_save", time.monotonic()), save(*a))[1])
    started = time.monotonic()
    await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), Staggered(["https://kaverihospital.in/"]))
    assert stamps["first_save"] - started < 1.0 < time.monotonic() - started


async def test_a_run_stops_at_the_time_limit_and_keeps_what_it_found(engine, session, redis, prefix) -> None:
    class Hang(FakeWeb):
        async def read_site(self, url):
            if "slow" in url:
                await asyncio.sleep(30)
            return await super().read_site(url)

    run = m.ResearchRun(trigger="manual", adapter_mode="web")
    session.add(run)
    session.commit()
    started = time.monotonic()
    await web_pipeline.execute_web_run(
        engine, run.id, web_settings(discover_max_seconds=1, verify_grace_seconds=1), "Chennai", redis,
        FakeSearch(["https://kaverihospital.in/", "https://slow.in/"]), Hang(HOSPITAL), FakeAI(), prefix=prefix,
        brief=SearchBrief(what="hospitals"),
    )
    session.expire_all()
    run = session.get_one(m.ResearchRun, run.id)
    assert time.monotonic() - started < 8 and run.status == "completed"
    assert "time limit" in (run.alert or "") and session.query(m.CompanyFound).count() == 1


async def test_stop_and_use_what_is_found(engine, session, redis, prefix) -> None:
    class Hang(FakeWeb):
        async def read_site(self, url):
            if "slow" in url:
                await asyncio.sleep(30)
            return await super().read_site(url)

    run = m.ResearchRun(trigger="manual", adapter_mode="web")
    session.add(run)
    session.commit()
    task = asyncio.create_task(web_pipeline.execute_web_run(
        engine, run.id, web_settings(verify_grace_seconds=1), "Chennai", redis,
        FakeSearch(["https://kaverihospital.in/", "https://slow.in/"]), Hang(HOSPITAL), FakeAI(), prefix=prefix,
        brief=SearchBrief(what="hospitals"),
    ))
    await asyncio.sleep(0.7)
    web_pipeline.STOP_REQUESTS.add(run.id)
    await asyncio.wait_for(task, 8)
    session.expire_all()
    done = session.get_one(m.ResearchRun, run.id)
    assert done.status == "completed" and "stopped" in (done.alert or "").lower()


def test_the_stop_endpoint_knows_unknown_and_finished_runs(rig) -> None:  # noqa: F811
    client, _, _ = rig
    assert client.post("/runs/999/stop").status_code == 404
    assert client.post("/runs/1/stop").status_code == 409  # run 1 is completed


# ---- filtering without a model, one batched call, cache ----------------------------------------------


async def test_aggregator_domains_are_dropped_by_code_without_opening_or_asking_a_model(general_run) -> None:
    web = FakeWeb(HOSPITAL)
    search = FakeSearch(["https://www.justdial.com/x", "https://en.wikipedia.org/wiki/y", "https://facebook.com/z", "https://kaverihospital.in/"])
    await general_run(SearchBrief(what="hospitals"), web, search)
    assert web.visited == ["kaverihospital.in"]


class OneCall:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    async def complete(self, **kw):
        self.calls += 1
        schema = kw["schema"]
        return type("R", (), {"parsed": schema.model_validate(self.reply)})()


def bare(domain, text):
    return Site(domain, (Page(f"https://{domain}/", text),))


async def test_one_batched_model_call_serves_every_site_and_a_value_not_on_the_page_is_dropped() -> None:
    a = bare("aaa.in", "Admissions: write to our office at office@aaa.in or visit us.")
    b = bare("bbb.in", "Welcome to BBB college. Nothing else.")
    provider = OneCall({"items": [
        {"domain": "aaa.in", "emails": ["office@aaa.in"], "phones": []},
        {"domain": "bbb.in", "emails": ["principal@bbb.in"], "phones": []},  # invented: not on the page
    ]})
    found = await model_contacts.extract_batch(provider, [a, b])
    assert provider.calls == 1
    assert [h.value for h in found["aaa.in"]] == ["office@aaa.in"] and "bbb.in" not in found


async def test_a_model_that_fails_gives_nothing_and_does_not_fail_the_run() -> None:
    class Down:
        async def complete(self, **kw):
            raise RuntimeError("down")

    assert await model_contacts.extract_batch(Down(), [bare("aaa.in", "x")]) == {}


async def test_a_repeated_domain_is_served_from_the_cache_without_a_new_fetch() -> None:
    inner = FakeWeb(HOSPITAL)
    cached = CachedFetcher(inner, FakeAsyncRedis(), "t", 7)
    await cached.read_site("https://kaverihospital.in/")
    await cached.read_site("https://kaverihospital.in/contact")
    assert len(inner.visited) == 1 and cached.hits == 1


async def test_a_repeated_search_is_served_from_the_cache() -> None:
    calls = []
    search = searx(lambda r: (calls.append(1), answer(["https://a.in/"]))[1], stats=SearchStats())
    search._redis = FakeAsyncRedis()
    await search.search("same", 0)
    await search.search("same", 0)
    assert len(calls) == 1


async def test_an_organisation_we_already_have_is_counted_as_already_known(general_run, session) -> None:
    await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    assert [k["name"] for k in run.report["known"]] and session.query(m.CompanyFound).count() == 1


# ---- contact extraction -------------------------------------------------------------------------------


def hits(html_text="", emails=(), phones=(), finds=(), domain="aaa.in"):
    page = Page(f"https://{domain}/contact", html_text, tuple(emails), tuple(phones), finds=tuple(finds))
    return contacts.collect(Site(domain, (page,)))


def test_mailto_and_tel_are_read_with_their_method_and_source() -> None:
    e, p = hits("Contact us", emails=["admissions@aaa.in"], phones=["+91 44 2345 6789"])
    assert e[0].value == "admissions@aaa.in" and e[0].source_url == "https://aaa.in/contact"
    assert p and e[0].evidence()["kind"] == "role"


def test_obfuscated_addresses_are_decoded() -> None:
    for text in ("write to office [at] aaa [dot] in", "write to office(at)aaa.in", "office (at) aaa (dot) in"):
        e, _ = hits(text)
        assert [h.value for h in e] == ["office@aaa.in"], text


def test_a_cloudflare_protected_address_is_decoded() -> None:
    key = 0x2A
    value = "office@aaa.in"
    encoded = f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in value)
    assert decode_cfemail(encoded) == value


def test_structured_data_contacts_are_used() -> None:
    e, p = hits("About", finds=[("email", "info@aaa.in", "structured data", '"email": "info@aaa.in"')])
    assert e and e[0].method == "structured data"


def test_a_role_address_ranks_above_a_personal_one() -> None:
    e, _ = hits("", emails=["ravi.kumar@aaa.in", "admissions@aaa.in"])
    assert e[0].value == "admissions@aaa.in" and e[1].evidence()["kind"] == "personal"


def test_an_address_is_never_guessed() -> None:
    e, p = hits("Welcome to AAA College. We are in Chennai.")
    assert e == [] and p == []


def test_other_domains_are_not_taken_as_the_organisation_contact() -> None:
    e, _ = hits("support@wix.com and someone@gmail.com")
    assert e == []


# ---- verification worker pool ---------------------------------------------------------------------------


async def test_verification_runs_in_parallel_but_no_more_than_the_worker_limit(general_run) -> None:
    running, peak = 0, 0

    class Web(FakeWeb):
        async def read_site(self, url):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.2)
            running -= 1
            return await super().read_site(url)

    sites = [org(f"h{i}hospital.in", f"H{i} Hospital", "We are a hospital.") for i in range(6)]
    await general_run(SearchBrief(what="hospitals", limit=6), Web(*sites), FakeSearch([f"https://{s.domain}/" for s in sites]))
    assert 1 < peak <= web_settings().web.verify_workers


# ---- the lead, auto-approve, secrets ----------------------------------------------------------------------


def test_an_unverified_row_cannot_be_approved_and_a_verified_one_sends_exactly_one_event(rig) -> None:  # noqa: F811
    client, _, redis = rig
    assert client.post("/results/4/approve").status_code in (409, 422)  # no contact: unverified
    assert client.post("/results/1/approve").status_code == 200
    client.post("/results/1/approve")  # again: nothing more is sent
    sent = published(client, redis)
    assert len(sent) == 1
    payload = sent[0]["payload"]
    assert payload["approved_by"] == "owner" and payload["sources"]


def test_the_lead_carries_every_contact_with_its_evidence(rig) -> None:  # noqa: F811
    from sqlalchemy.orm import Session

    client, engine, redis = rig
    with Session(engine) as s:
        c = s.get(m.CompanyFound, 1)
        proof = {"source_url": "https://example.in/contact", "fetched_at": "2026-12-16T06:00:00+00:00", "snippet": "mail info@example.in", "method": "mailto"}
        c.extra = {**c.extra, "contacts": {"emails": [{"value": "info@example.in", "kind": "role", **proof}], "phones": []}}
        s.commit()
    client.post("/results/1/approve")
    payload = published(client, redis)[0]["payload"]
    assert payload["emails"][0]["value"] == "info@example.in" and payload["emails"][0]["evidence"]["method"] == "mailto"
    assert payload["emails"][0]["kind"] == "role"


def test_auto_approve_is_off_by_default_and_switching_it_on_is_audited(rig) -> None:  # noqa: F811
    from app.kit import kit  # noqa: F401
    from app.main import app

    client, _, redis = rig
    app.state.runner._redis = redis
    assert client.get("/settings").json()["auto_approve_verified"] is False
    assert client.put("/settings", json={"enabled": True, "auto_approve_verified": True}).status_code == 200
    assert client.get("/settings").json()["auto_approve_verified"] is True

    async def audit():
        return [f for _, f in await redis.xrange(f"{app.state.runner.prefix}:audit:research-agent")]

    entries = client.portal.call(audit)
    assert any(e.get(b"action") == b"auto_approve_switched" and e.get(b"enabled") == b"True" for e in entries)


def test_the_blocked_list_is_configuration_not_code() -> None:
    assert "justdial.com" in WebSettings().blocked_domains
    assert WebSettings(blocked_domains=("x.test",)).blocked_domains == ("x.test",)


def test_the_api_key_is_in_no_page_response_or_settings(rig) -> None:  # noqa: F811
    client, _, redis = rig
    from app.main import app

    app.state.runner._redis = redis
    for path in ("/settings", "/runs/1", "/runs/1/report", "/runs"):
        body = client.get(path).text
        assert "sk-or-" not in body and "api_key" not in body.lower()
