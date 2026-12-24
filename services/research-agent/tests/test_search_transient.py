"""A slow moment on the network must not black out web search.

What went wrong in a real run (10 electric shops in India): bing and yahoo both timed out once. SearXNG then
paused them and answered every other query of the same run with "Suspended: timeout". The agent counted each
of those answers as a new failure, skipped both engines for ten minutes and the run ended with no candidates.

Everything is local: a fake SearXNG (httpx.MockTransport) that pauses an engine the way the real one does."""
import re
import time
from pathlib import Path

import httpx
import pytest

from cargoflow_shared.adapters import AdapterError

from app.adapters.web.search import SearXNGSearch
from app.config import WebSettings

SETTINGS = Path(__file__).resolve().parents[3] / "infra" / "searxng" / "settings.yml"


class PausingSearXNG:
    """Fake SearXNG. Until `recovers_at` every engine is paused, as SearXNG does after a timeout."""

    def __init__(self, recovers_at: float = 0.0, reason: str = "Suspended: timeout") -> None:
        self.recovers_at, self.reason, self.calls = recovers_at, reason, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        engines = request.url.params["engines"].split(",")
        self.calls.append(engines)
        if time.monotonic() < self.recovers_at:
            return httpx.Response(200, json={"results": [], "unresponsive_engines": [[e, self.reason] for e in engines]})
        return httpx.Response(
            200, json={"results": [{"url": "https://shop.in/", "engines": [engines[0]]}], "unresponsive_engines": []}
        )


def searcher(handler, engines=("bing", "yahoo"), **kw) -> SearXNGSearch:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SearXNGSearch("http://searxng.test:8080", client, engines=engines, **kw)


# ---- SearXNG's own pause is not a new failure ------------------------------------------------------------


async def test_searxngs_suspended_answers_do_not_skip_an_engine_for_ten_minutes() -> None:
    search = searcher(PausingSearXNG(recovers_at=float("inf")), retry_pause=0)
    for i in range(6):  # the other queries of the run, all answered "Suspended: timeout"
        with pytest.raises(AdapterError):
            await search.search(f"electric shops {i}", 0)
    assert all(s["state"] != "skipped" for s in search.sources())


async def test_paused_engines_are_asked_again_once_they_recover() -> None:
    paused = {"bing", "yahoo"}
    seen: list[list[str]] = []

    def handler(request):
        engines = request.url.params["engines"].split(",")
        seen.append(engines)
        echoes = [[e, "Suspended: timeout"] for e in engines if e in paused]
        results = [{"url": f"https://{e}.in/", "engines": [e]} for e in engines if e not in paused]
        return httpx.Response(200, json={"results": results, "unresponsive_engines": echoes})

    search = searcher(handler, engines=("bing", "yahoo", "ddg"))
    for i in range(4):
        assert await search.search(f"q{i}", 0) == ["https://ddg.in/"]  # only ddg answers meanwhile
    paused.clear()  # SearXNG's pause has run out
    assert len(await search.search("after", 0)) == 3
    assert seen[-1] == ["bing", "yahoo", "ddg"]  # the paused engines were never written off


async def test_a_real_failure_still_counts_and_skips_the_engine() -> None:
    """The circuit breaker is unchanged for answers that are not SearXNG's echo."""

    def handler(request):
        body = {"results": [{"url": "https://a.in/", "engines": ["bing"]}], "unresponsive_engines": [["yahoo", "timeout"]]}
        return httpx.Response(200, json=body)

    search = searcher(handler, failures_before_skip=2)
    await search.search("one", 0)
    await search.search("two", 0)
    assert {s["engine"]: s["state"] for s in search.sources()}["yahoo"] == "skipped"


async def test_the_reason_shown_for_a_paused_engine_is_kept_when_no_other_reason_is_known() -> None:
    search = searcher(PausingSearXNG(recovers_at=float("inf"), reason="Suspended: CAPTCHA"), retry_pause=0)
    with pytest.raises(AdapterError):
        await search.search("q", 0)
    assert {s["engine"]: s["reason"] for s in search.sources()}["bing"] == "Suspended: CAPTCHA"


# ---- a short pause, then one more try ---------------------------------------------------------------------


async def test_a_query_that_only_met_paused_engines_waits_a_moment_and_asks_again() -> None:
    fake = PausingSearXNG(recovers_at=time.monotonic() + 0.25)
    search = searcher(fake, retry_pause=0.4)
    started = time.monotonic()
    assert await search.search("electric shops in India", 0) == ["https://shop.in/"]
    assert len(fake.calls) == 2 and time.monotonic() - started >= 0.35


async def test_a_plain_timeout_is_waited_for_too() -> None:
    answers = iter([[["bing", "timeout"], ["yahoo", "timeout"]], []])

    def handler(request):
        echoes = next(answers)
        results = [] if echoes else [{"url": "https://shop.in/", "engines": ["bing"]}]
        return httpx.Response(200, json={"results": results, "unresponsive_engines": echoes})

    search = searcher(handler, retry_pause=0.2)
    started = time.monotonic()
    assert await search.search("q", 0) == ["https://shop.in/"]
    assert time.monotonic() - started >= 0.15


def test_the_pause_is_short_by_default() -> None:
    """A pause longer than SearXNG's own back-off would make a failed search drag on for nothing."""
    assert 0 < WebSettings().search_retry_pause <= 3


async def test_a_blocked_engine_is_not_waited_for() -> None:
    """CAPTCHA and access-denied do not clear in a few seconds: do not sleep."""

    def handler(request):
        return httpx.Response(200, json={"results": [], "unresponsive_engines": [["bing", "CAPTCHA"], ["yahoo", "CAPTCHA"]]})

    search = searcher(handler, retry_pause=5)
    started = time.monotonic()
    with pytest.raises(AdapterError, match="CAPTCHA"):
        await search.search("q", 0)
    assert time.monotonic() - started < 1


async def test_a_blocked_engine_that_is_paused_is_not_waited_for_either() -> None:
    search = searcher(PausingSearXNG(recovers_at=float("inf"), reason="Suspended: CAPTCHA"), retry_pause=5)
    started = time.monotonic()
    with pytest.raises(AdapterError, match="CAPTCHA"):
        await search.search("q", 0)
    assert time.monotonic() - started < 1


async def test_a_mix_of_blocked_and_slow_engines_is_not_waited_for() -> None:
    def handler(request):
        return httpx.Response(200, json={"results": [], "unresponsive_engines": [["bing", "timeout"], ["yahoo", "CAPTCHA"]]})

    search = searcher(handler, retry_pause=5)
    started = time.monotonic()
    with pytest.raises(AdapterError):
        await search.search("q", 0)
    assert time.monotonic() - started < 1


async def test_when_the_engines_stay_down_the_search_still_ends_with_the_same_clear_error() -> None:
    search = searcher(PausingSearXNG(recovers_at=float("inf")), retry_pause=0.05)
    with pytest.raises(AdapterError, match="no search engine answered"):
        await search.search("q", 0)


# ---- the engines asked for are engines SearXNG really runs, with timeouts that fit a slow line -----------


def live_lines() -> list[str]:
    return [line for line in SETTINGS.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")]


def test_search_does_not_ask_for_an_engine_this_searxng_never_loads() -> None:
    """startpage is `inactive: true` in the SearXNG image (proof-of-work captcha). Asking for it silently runs
    every default engine instead, so the agent believed it had a third source that never existed."""
    assert "startpage" not in WebSettings().search_engines
    assert not [line for line in live_lines() if "startpage" in line]


def test_every_engine_the_agent_asks_for_is_kept_and_switched_on_in_searxng() -> None:
    text = "\n".join(live_lines())
    kept = set(re.findall(r"^\s+- (\w+)\s*$", text.split("keep_only:", 1)[1].split("\n\n", 1)[0], re.M))
    switched_on = set(re.findall(r"- name: (\w+)\n\s+disabled: false", text))
    for engine in WebSettings().search_engines:
        assert engine in kept and engine in switched_on, engine


def test_the_agent_waits_longer_than_searxng_does() -> None:
    """If the agent gave up first it could not tell which engine was slow, and would count the wrong one."""
    searxng_longest = float(re.search(r"^\s+max_request_timeout:\s*([\d.]+)", "\n".join(live_lines()), re.M).group(1))
    assert WebSettings().search_timeout > searxng_longest


def test_the_engines_get_enough_time_for_a_slow_connection() -> None:
    """bing took 3.5 s to answer one request on the machine this ran on, and 4 s was the limit."""
    text = "\n".join(live_lines())
    assert float(re.search(r"^\s+request_timeout:\s*([\d.]+)", text, re.M).group(1)) >= 6
    engine_timeouts = re.findall(r"^\s+timeout:\s*([\d.]+)", text, re.M)
    assert engine_timeouts and all(float(t) >= 6 for t in engine_timeouts)


def test_searxng_pauses_a_failing_engine_for_less_than_the_agent_waits() -> None:
    text = "\n".join(live_lines())
    ban = float(re.search(r"^\s+max_ban_time_on_fail:\s*([\d.]+)", text, re.M).group(1))
    assert ban < WebSettings().search_retry_pause
