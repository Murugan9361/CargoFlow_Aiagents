"""Rankings ("top", "best") and large requests: batches, live progress, Stop, approval by batch, the run's maximum.

A fake search engine, fake websites and a fake model server are used here, in tests only."""
import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_chatbot import bot, orgs, searched  # noqa: F401
from test_original_data import ABOUT, FETCHED, place
from test_web_pipeline import FakeSearch, FakeWeb, rows, run_web  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m, sources
from app.adapters.web.fetch import Page
from app.brief import SearchBrief, from_message
from app.kit import order_reply
from app.main import app  # noqa: F401  (the service, with every table it uses)
from app.services import confidence, progress, rankings, web_pipeline

RANK_URL = "https://rankings.health.gov.in/hospitals/2026"
BLOG_URL = "https://bestlists.example/top-10-hospitals-in-india"
TOP = SearchBrief(what="hospitals", limit=5, country="IN", ranking="top")
NAMES = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]


def hospital(name, i):
    return place(f"{name.lower()}-hospital.in", f"{name} Hospital", "We are a multispeciality hospital.",
                 f"{10 + i} MG Road, New Delhi 110001, India.", phone=f"+91 11 2345 67{10 + i}", email=f"info@{name.lower()}-hospital.in")


SITES = {name: hospital(name, i) for i, name in enumerate(NAMES)}


def ranking_page(entries, url=RANK_URL, title="National Hospital Ranking 2026", published="2026-08-15"):
    text = "\n".join([title, *(f"{n}. {t}" for n, t, _ in entries), ABOUT, ABOUT])
    return Page(url, text, title=title, published=published, fetched_at=FETCHED, entries=tuple(entries))


def linked(n, name):
    return (n, f"{name} Hospital, New Delhi", f"https://{name.lower()}-hospital.in/")


def named(n, name):
    return (n, f"{name} Hospital, New Delhi", "")


RANKED = [linked(1, "Alpha"), named(2, "Beta"), named(3, "Gamma"), linked(4, "Delta"), linked(5, "Epsilon"), linked(6, "Zeta")]


# ---- "top" needs a published ranking ---------------------------------------------------------------------------


async def test_a_top_request_takes_a_published_ranking_and_shows_its_link_and_date(run_web, session) -> None:
    search = FakeSearch(by_query={'"Beta Hospital"': ["https://beta-hospital.in/"], '"Gamma Hospital"': [],
                                  "ranking": [BLOG_URL, RANK_URL]})
    web = FakeWeb(*SITES.values(), pages={RANK_URL: ranking_page(RANKED), BLOG_URL: ranking_page(RANKED, BLOG_URL, "Best Lists")})
    run = await run_web(search, web, city="India", brief=TOP)

    found = run.report["ranking"]
    assert (found["status"], found["source_url"], found["source_type"]) == ("found", RANK_URL, "government")
    assert found["published"] == "2026-08-15" and found["fetched_at"] == FETCHED and found["title"] == "National Hospital Ranking 2026"
    assert [(e["rank"], e["name"]) for e in found["entries"]][:3] == [(1, "Alpha Hospital"), (2, "Beta Hospital"), (3, "Gamma Hospital")]
    assert all("Hospital" in e["snippet"] for e in found["entries"])  # each place in the ranking with the words it stands on

    saved = {r.name: r for r in rows(session)}
    assert set(saved) == {"Alpha Hospital", "Beta Hospital", "Gamma Hospital", "Delta Hospital", "Epsilon Hospital"}  # the first five
    for rank, name in enumerate(["Alpha", "Beta", "Gamma", "Delta", "Epsilon"], 1):
        ranked = saved[f"{name} Hospital"].extra["ranking"]
        assert ranked["value"] == rank and ranked["source_url"] == RANK_URL and ranked["source_type"] == "government"
        assert ranked["fetched_at"] == FETCHED and f"{name} Hospital" in ranked["snippet"]
    # Beta was only named: its own website was searched for, read and confirmed like any other.
    assert saved["Beta Hospital"].domain == "beta-hospital.in"
    assert saved["Beta Hospital"].extra["fields"]["email"]["source_url"] == "https://beta-hospital.in/"

    snap = progress.snapshot(session, run)
    assert snap["ranking"]["source_url"] == RANK_URL and snap["ranking"]["published"] == "2026-08-15"
    assert [(r["rank"], r["name"]) for r in sorted(snap["rows"], key=lambda r: r["rank"])] == [
        (1, "Alpha Hospital"), (2, "Beta Hospital"), (3, "Gamma Hospital"), (4, "Delta Hospital"), (5, "Epsilon Hospital")]
    note = progress.ranking_note(run)
    assert RANK_URL in note and "dated 2026-08-15" in note and "government" in note and "read 2026-12-22" in note
    assert note in snap["summary"]


async def test_a_ranked_name_with_no_website_of_its_own_is_shown_unverified_and_cannot_be_approved(run_web, session) -> None:
    search = FakeSearch(by_query={'"Beta Hospital"': ["https://beta-hospital.in/"], '"Gamma Hospital"': ["https://www.justdial.com/gamma"],
                                  "ranking": [RANK_URL]})
    web = FakeWeb(*SITES.values(), pages={RANK_URL: ranking_page(RANKED)})
    await run_web(search, web, city="India", brief=TOP)
    gamma = next(r for r in rows(session) if r.name == "Gamma Hospital")
    status = session.scalar(select(m.ResearchResult.status).where(m.ResearchResult.company_id == gamma.id))
    assert status == "Needs review" and gamma.extra["listed_only"] is True and gamma.domain is None
    name = gamma.extra["fields"]["company_name"]
    assert name["status"] == "unverified" and name["source_url"] == RANK_URL and name["source_type"] == "secondary"
    for key in ("email", "phone"):
        assert gamma.extra["fields"][key]["note"] == "Not found on a public source"
    reason = confidence.approvable(gamma.extra)
    assert reason.startswith("It is named by a published list only") and "Nothing is confirmed on its own website" in reason
    assert "justdial" not in web.visited and "gamma-hospital.in" not in web.visited  # nothing was guessed or opened for it


async def test_with_no_published_ranking_it_says_so_states_the_criteria_and_ranks_nothing(run_web, session) -> None:
    urls = [f"https://{n.lower()}-hospital.in/" for n in NAMES[:3]]
    search = FakeSearch(urls, by_query={"ranking": [BLOG_URL, "https://en.wikipedia.org/wiki/List_of_hospitals_in_India"]})
    web = FakeWeb(*SITES.values(), pages={BLOG_URL: ranking_page(RANKED, BLOG_URL, "Top 10 hospitals | Best Lists")})
    run = await run_web(search, web, city="India", brief=TOP)

    found = run.report["ranking"]
    assert found["status"] == "none" and found["note"] == rankings.NO_RANKING and found["criteria"] == rankings.CRITERIA
    assert {x["url"]: x["reason"] for x in found["looked_at"]}[BLOG_URL] == "not a government, accreditation or recognised ranking source"
    assert "entries" not in found
    saved = rows(session)
    assert len(saved) == 3 and all("ranking" not in r.extra for r in saved)  # found by the search, and not ranked
    snap = progress.snapshot(session, run)
    assert all(r["rank"] is None for r in snap["rows"])
    assert rankings.NO_RANKING in snap["summary"] and "They are not ranked" in snap["summary"]


async def test_a_page_with_only_a_few_numbers_is_not_a_ranking(run_web, session) -> None:
    search = FakeSearch(by_query={"ranking": [RANK_URL]})
    web = FakeWeb(*SITES.values(), pages={RANK_URL: ranking_page(RANKED[:3])})
    run = await run_web(search, web, city="India", brief=TOP)
    assert run.report["ranking"]["status"] == "none"
    assert run.report["ranking"]["looked_at"][0]["reason"] == "it shows no numbered ranking that could be read"


@pytest.mark.parametrize(
    "domain,title,kind",
    [
        ("rankings.health.gov.in", "National Hospital Ranking", "government"),
        ("ed.gov", "College Scorecard", "government"),
        ("bildung.gouv.fr", "Classement", "government"),
        ("healthcare-accreditation-board.org", "Accredited hospitals", "accreditation body"),
        ("bestlists.example", "Top 10 hospitals | Best Lists", None),
        ("myhospitalblog.com", "The 10 best hospitals, ranked by our editors", None),
        ("wikipedia.org", "List of hospitals", None),
        ("linkedin.com", "Top hospitals", None),
    ],
)
def test_only_a_government_an_accreditation_body_or_a_recognised_publisher_can_rank(domain, title, kind) -> None:
    assert sources.ranking_authority(domain, title) == kind


def test_recognised_ranking_publishers_are_configuration_and_can_be_extended() -> None:
    assert sources.ranking_authority("rankings.example.org", "World ranking") is None
    sources.configure(publishers=("rankings.example.org",))
    try:
        assert sources.ranking_authority("rankings.example.org", "World ranking") == "ranking publisher"
    finally:
        sources.configure()


def test_the_date_of_a_ranking_is_the_one_the_page_gives_never_the_time_it_was_read() -> None:
    assert rankings.published(Page("https://x.gov/", "t", title="Ranking", published="2025-03-01T00:00:00Z", fetched_at=FETCHED)) == "2025-03-01"
    assert rankings.published(Page("https://x.gov/", "t", title="National Ranking 2024", fetched_at=FETCHED)) == "2024"
    assert rankings.published(Page("https://x.gov/", "t", title="National Ranking", fetched_at=FETCHED)) == "not stated"


def test_a_top_request_tells_the_owner_that_a_ranking_source_is_looked_for() -> None:
    reply = order_reply(from_message("find the topest 100 hospital in india"))
    assert reply["action"]["args"] == {"what": "hospitals", "city": "India", "country": "IN", "limit": 100, "ranking": "top"}
    assert "I understand: find the top 100 hospitals in India." in reply["summary"]
    assert "published ranking first and show its source; if there is none I will say so" in reply["summary"]


# ---- large requests: batches, progress, Stop --------------------------------------------------------------------


async def test_a_large_request_is_collected_in_batches_with_true_numbers(run_web, session) -> None:
    sites = [hospital(f"Unit{i}", i) for i in range(7)]
    run = await run_web(FakeSearch([f"https://{s.domain}/" for s in sites]), FakeWeb(*sites), city="India",
                        brief=SearchBrief(what="hospitals", limit=5, country="IN"), batch_size=2)
    assert run.report["batches"] == {"size": 2, "total": 3, "wanted": 5}
    saved = rows(session)
    assert len(saved) == 5 and sorted(r.extra["batch"] for r in saved) == [1, 1, 2, 2, 3]
    snap = progress.snapshot(session, run)
    assert [(b["number"], b["state"], b["rows"], b["verified"], b["ready"], b["sent"]) for b in snap["batches"]] == [
        (1, "complete", 2, 2, 2, 0), (2, "complete", 2, 2, 2, 0), (3, "complete", 1, 1, 1, 0)]
    assert sorted(r["batch"] for r in snap["rows"]) == [1, 1, 2, 2, 3]
    assert run.flow_state == "awaiting_approval"  # a finished run waits for a person, whatever its size


def test_the_live_line_of_a_large_run_says_how_many_are_verified_and_which_batch_it_is_on() -> None:
    run = m.ResearchRun(id=1, status="running", query={"what": "hospitals", "city": "India", "limit": 100},
                        report={"batches": {"size": 25, "total": 4, "wanted": 100}, "phase": {"discover": "running"}, "elapsed_s": 95.2})
    counts = {"organisations": 36, "verified": 34, "with_contact": 34, "duplicates_removed": 0, "approved": 0, "sent": 0}
    funnel = {"discovered": 212, "dropped_discover": 40, "confirmed": 36, "dropped_verify": 12}
    assert progress.progress_line(run, counts, funnel) == {
        "stage": "discover", "text": "Verified 34 of 100 · batch 2 of 4 · 36 found · 212 websites, 95 s"}
    run.status = "completed"
    assert progress.progress_line(run, counts, funnel) is None  # only a run in progress has a live line


def test_the_search_allowance_of_a_run_grows_with_its_batches() -> None:
    web = web_settings().web
    one, four = web.per_run_limits(1)["searxng"], web.per_run_limits(4)["searxng"]
    assert four > 3 * one and web.batches(100) == 4 and web.batches(10) == 1 and web.batches(5000) == web.batches(web.max_per_run)


class SlowWeb(FakeWeb):
    """Websites that take a moment to answer; the owner presses Stop after the second one."""

    async def read_site(self, url):
        site = await super().read_site(url)
        if len(self.visited) == 2:
            web_pipeline.STOP_REQUESTS.add(self.run_id)
        if len(self.visited) > 2:
            await asyncio.sleep(0.7)
        return site


async def test_stop_keeps_what_was_found_and_says_what_was_not_looked_at(run_web, session) -> None:
    sites = [hospital(f"Unit{i}", i) for i in range(8)]
    web = SlowWeb(*sites)
    web.run_id = (session.scalar(select(m.ResearchRun.id).order_by(m.ResearchRun.id.desc()).limit(1)) or 0) + 1
    try:
        run = await run_web(FakeSearch([f"https://{s.domain}/" for s in sites]), web, city="India",
                            brief=SearchBrief(what="hospitals", limit=8, country="IN"), verify_workers=1, batch_size=2)
    finally:
        web_pipeline.STOP_REQUESTS.discard(web.run_id)
    assert run.id == web.run_id and run.status == "completed" and run.flow_state == "awaiting_approval"
    saved = rows(session)
    assert 2 <= len(saved) < 8  # what was found before Stop is kept for review
    assert "stopped" in (run.alert or "").lower()
    reasons = session.scalars(select(m.ResearchCandidate.drop_reason).where(m.ResearchCandidate.drop_reason.is_not(None))).all()
    assert "not looked at: the run was stopped" in reasons  # the rest is recorded, never silently lost


# ---- the chat: batches approved one at a time, and the run's maximum ------------------------------------------------


@pytest.fixture
def small_batches(bot, monkeypatch):  # noqa: F811
    """The same service with batches of two, so a five-row search has three of them."""
    monkeypatch.setenv("WEB_BATCH_SIZE", "2")
    settings = web_settings(batch_size=2)
    bot.world.settings = bot.runner.settings = settings
    return bot


def test_each_batch_is_approved_on_its_own_and_nothing_is_sent_twice(small_batches) -> None:
    bot = small_batches
    started = searched(bot, "find 5 hospitals in Chennai", sites=orgs("hospital", 6))
    assert "collected in batches of 2, and each batch can be approved on its own" in started.text
    assert [(b["number"], b["ready"]) for b in bot.snap(1)["batches"]] == [(1, 2), (2, 2), (3, 1)]
    assert bot.sent() == []  # nothing goes anywhere until a person approves

    said = bot.say("Approve batch 1")
    assert len(bot.sent()) == 2 and bot.model.requests == []  # read by code, and exactly that batch was sent
    assert [(b["number"], b["ready"], b["sent"]) for b in bot.snap(1)["batches"]] == [(1, 0, 2), (2, 2, 0), (3, 1, 0)]
    assert "2" in said.text

    again = bot.client.post("/runs/1/approve", json={"batch": 1})  # the same batch once more: nothing new is sent
    assert again.status_code == 200 and len(bot.sent()) == 2
    second = bot.client.post("/runs/1/approve", json={"batch": 2})
    assert second.status_code == 200 and len(bot.sent()) == 4
    assert bot.client.post("/runs/1/approve", json={"batch": 9}).status_code == 404

    bot.say("approve all")
    sent = bot.sent()
    assert len(sent) == 5 == len(set(sent))  # one event for each row, none twice


def test_a_batch_with_verified_rows_can_be_approved_while_the_search_goes_on(small_batches) -> None:
    bot = small_batches
    searched(bot, "find 5 hospitals in Chennai", sites=orgs("hospital", 6))
    with Session(bot.engine) as s:  # the search is still running: batch 3 has one of its two rows
        run = s.get(m.ResearchRun, 1)
        run.status, run.flow_state = "running", "collecting"
        s.commit()
    batches = {b["number"]: b for b in bot.snap(1)["batches"]}
    assert {n: b["state"] for n, b in batches.items()} == {1: "complete", 2: "complete", 3: "collecting"}
    # A batch need not be complete: any batch that holds a verified row that has not been sent can be approved.
    assert all(b["can_approve"] and b["why_not"] is None for b in batches.values())

    whole = bot.client.post("/runs/1/approve", json={})
    assert whole.status_code == 409 and "still running" in whole.json()["detail"] and bot.sent() == []  # the whole run waits for its end

    early = bot.client.post("/runs/1/approve", json={"batch": 3})  # still collecting, one verified row
    assert early.status_code == 200 and len(bot.sent()) == 1
    done = bot.client.post("/runs/1/approve", json={"batch": 1})
    assert done.status_code == 200 and len(bot.sent()) == 3
    assert bot.snap(1)["gate"]["state"] == "collecting"  # the run itself goes on collecting
    after = {b["number"]: b for b in bot.snap(1)["batches"]}
    assert not after[1]["can_approve"] and after[1]["why_not"] == "All 2 verified rows in this batch were already sent"
    again = bot.client.post("/runs/1/approve", json={"batch": 1})
    assert again.status_code in (200, 409) and len(bot.sent()) == 3  # a second click sends nothing more


def test_more_than_one_run_holds_is_said_and_the_run_keeps_what_was_asked(bot) -> None:  # noqa: F811
    said = bot.say("find 500 hospitals in India")
    assert "You asked for 500. One run holds at most 200, so this run looks for 200; the rest can come in a follow-up run." in said.text
    _, city, brief = bot.world.started[-1]
    assert (city, brief.what, brief.limit, brief.asked, brief.country) == ("India", "hospitals", 200, 500, "IN")
    snap = bot.snap(1)
    assert snap["query"]["count"] == 200 and snap["query"]["asked"] == 500
    assert "default" not in said.text.lower()  # a number that was given is never replaced by the default


def test_the_request_for_the_top_100_runs_as_one_search_in_four_batches(bot) -> None:  # noqa: F811
    said = bot.say("find the topest 100 hospital in india")
    _, city, brief = bot.world.started[-1]
    assert (city, brief.what, brief.limit, brief.ranking, brief.country) == ("India", "hospitals", 100, "top", "IN")
    assert "I understand: find the top 100 hospitals in India." in said.text and "batches of 25" in said.text
    snap = bot.snap(1)
    assert snap["query"]["title"] == "Top 100 hospitals in India" and snap["query"]["count"] == 100
    assert snap["query"]["count_defaulted"] is False and "default of 10" not in said.text
    with Session(bot.engine) as s:
        assert s.get(m.ResearchRun, 1).report["batches"] == {"size": 25, "total": 4, "wanted": 100}
