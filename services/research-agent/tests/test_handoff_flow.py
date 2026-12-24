"""The hand-off between stages: every website a search offers is a row, every row ends saved or dropped with a
reason, the stages say so honestly, and nothing outside SearXNG is searched. Local fakes only."""
import asyncio
import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_general_search import FILLER, HOSPITAL, general_run, org  # noqa: F401
from test_real_flow import make_run  # noqa: F401
from test_review_handoff import rig  # noqa: F401
from test_web_pipeline import FakeAI, FakeSearch, FakeWeb  # noqa: F401
from web_helpers import no_network, web_settings  # noqa: F401

from app import models as m
from app.adapters.web.fetch import FetchError, Page, Site
from app.ai import ModelReader
from app.brief import SearchBrief
from app.services import progress, web_pipeline
from cargoflow_shared.llm import providers as llm

ROOT = Path(__file__).resolve().parents[3]


def candidates(session, run_id):
    return list(session.scalars(select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run_id).order_by(m.ResearchCandidate.id)))


def hospitals(n):
    """Each with its own phone and address: two organisations that share either are one organisation."""
    return [
        org(f"h{i}hospital.in", f"H{i} Hospital", "We are a hospital.",
            office=f"{10 + i} Mount Road, Chennai 600002, India.",
            body=FILLER.replace("2345 6789", f"2345 {1000 + i}"))
        for i in range(n)
    ]


def urls(sites):
    return [f"https://{s.domain}/" for s in sites]


# ---- the hand-off invariant ------------------------------------------------------------------------------


async def test_every_candidate_ends_saved_or_dropped_with_a_reason(general_run, session) -> None:
    good = hospitals(3)
    junk = ["https://www.justdial.com/x", "https://example.in/blog/top-10-hospitals-in-chennai", "https://nowhere.in/"]
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(*good), FakeSearch([*junk, *urls(good)]))
    rows = candidates(session, run.id)
    assert len(rows) == 6
    assert {r.status for r in rows} <= {"saved", "dropped"}  # none left undecided
    assert all(r.drop_reason for r in rows if r.status == "dropped")
    saved = [r for r in rows if r.status == "saved"]
    assert len(saved) == 3 == session.scalar(select(func.count()).select_from(m.CompanyFound).where(m.CompanyFound.run_id == run.id))
    # in = out + dropped
    assert len(rows) == len(saved) + sum(1 for r in rows if r.status == "dropped")
    assert web_pipeline.reconcile(session, run.id) == {"in": 6, "saved": 3, "dropped": 3}


async def test_twenty_discovered_rows_reach_verify_and_review_with_the_same_run_id(general_run, session) -> None:
    """The regression for the screenshot: 20 found, 0 reviewed."""
    sites = hospitals(20)
    run = await general_run(SearchBrief(what="hospitals", limit=20), FakeWeb(*sites), FakeSearch(urls(sites)))
    rows = candidates(session, run.id)
    assert len(rows) == 20 and {r.run_id for r in rows} == {run.id}
    assert all(r.stage in ("review", "verify") and r.status == "saved" for r in rows)
    ids = {r.company_id for r in rows}
    assert session.scalar(select(func.count()).select_from(m.ResearchResult).where(m.ResearchResult.run_id == run.id)) == 20
    assert len(ids) == 20 and None not in ids
    snap = progress.snapshot(session, run)
    assert snap["funnel"]["discovered"] == 20 and snap["funnel"]["confirmed"] == 20
    assert len(snap["rows"]) == 20  # Review shows them all, none lost between the stages


async def test_a_reason_is_kept_for_every_site_that_was_not_confirmed(general_run, session) -> None:
    hotel = org("palarhotel.in", "Palar Hotel", "We are a hotel with rooms.")
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL, hotel), FakeSearch(["https://kaverihospital.in/", "https://palarhotel.in/", "https://closed.in/"]))
    why = {r.domain: r.drop_reason for r in candidates(session, run.id) if r.status == "dropped"}
    assert "never mentions" in why["palarhotel.in"]
    assert "could not be opened" in why["closed.in"]


async def test_a_mismatch_between_stages_fails_loudly(general_run, session, monkeypatch) -> None:
    """A candidate left undecided is never quietly reported as Done: the run fails with the numbers."""
    drop = web_pipeline._Organisations.drop
    monkeypatch.setattr(web_pipeline._Organisations, "drop", lambda self, lead, stage, reason: None)  # forget the reason
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(), FakeSearch(["https://closed.in/"]))
    assert run.status == "failed" and "Hand-off mismatch" in run.alert and "never decided" in run.alert
    monkeypatch.setattr(web_pipeline._Organisations, "drop", drop)


# ---- honest stage status --------------------------------------------------------------------------------


def snapshot_for(engine, **candidate_rows):
    make_run(engine, status="completed", stage="prepare")
    with Session(engine) as s:
        for stage, status, reason, n in candidate_rows["rows"]:
            for i in range(n):
                s.add(m.ResearchCandidate(run_id=2, url=f"https://{reason}{i}.in/", stage=stage, status=status, drop_reason=reason))
        s.commit()
        return {x["key"]: x for x in progress.snapshot(s, s.get(m.ResearchRun, 2))["stages"]}


def test_input_with_no_output_is_amber_with_the_top_reasons(rig) -> None:  # noqa: F811
    _, engine, _ = rig
    by = snapshot_for(engine, rows=[("verify", "dropped", "never mentions it companies", 5), ("verify", "dropped", "could not be opened", 2)])
    assert by["verify"]["state"] == "done" and by["verify"]["tone"] == "amber"
    assert by["verify"]["note"].startswith("Done · 0 passed") and "5 never mentions it companies" in by["verify"]["note"]
    assert by["review"]["state"] == "skipped" and "nothing received from Verify" in by["review"]["note"]


def test_a_stage_with_no_input_is_skipped_not_green(rig) -> None:  # noqa: F811
    _, engine, _ = rig
    by = snapshot_for(engine, rows=[("discover", "dropped", "not an organisation's own website (directory, news, social or article)", 4)])
    assert by["discover"]["tone"] == "amber" and "0 passed" in by["discover"]["note"]
    assert by["verify"]["state"] == "skipped" and by["verify"]["note"] == "Skipped: nothing received from Discover."


def test_a_search_that_found_nothing_says_so(rig) -> None:  # noqa: F811
    _, engine, _ = rig
    by = snapshot_for(engine, rows=[])
    assert by["discover"]["tone"] == "amber" and "nothing found" in by["discover"]["note"]


async def test_a_crash_in_a_worker_marks_the_stage_failed_with_the_message(general_run, session, monkeypatch) -> None:
    def boom(*a):
        raise RuntimeError("the checker crashed")

    monkeypatch.setattr(web_pipeline.general, "diagnose", boom)
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL), FakeSearch(["https://kaverihospital.in/"]))
    assert run.status == "failed" and "the checker crashed" in run.alert
    by = {x["key"]: x for x in progress.snapshot(session, run)["stages"]}
    assert by["verify"]["state"] == "failed" and "the checker crashed" in by["verify"]["note"]


# ---- the count rules ------------------------------------------------------------------------------------


async def test_the_list_never_exceeds_the_requested_number_and_reserves_fill_in(general_run, session) -> None:
    bad = org("junkone.in", "Junk One", "We sell shoes.")
    good = hospitals(6)
    run = await general_run(SearchBrief(what="hospitals", limit=3), FakeWeb(bad, *good), FakeSearch(urls([bad, *good])))
    run.query = {"what": "hospitals", "city": "Chennai", "limit": 3}
    session.commit()
    snap = progress.snapshot(session, run)
    assert len(snap["rows"]) == 3  # capped at the target, though the first candidate dropped out
    assert snap["query"]["count"] == 3
    f = snap["funnel"]
    assert f["saved"] == 3 and f["discovered"] >= 4
    discover = next(x for x in snap["stages"] if x["key"] == "discover")
    assert "of" not in str(discover["counts"]) and discover["counts"]["found"] == f["discovered"]


# ---- review lists everyone ------------------------------------------------------------------------------


async def test_review_lists_unverified_rows_with_their_reason(general_run, session) -> None:
    unsure = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=FILLER.replace("Call +91 44 2345 6789.", ""))
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(HOSPITAL, unsure), FakeSearch(urls([HOSPITAL, unsure])))
    rows = progress.snapshot(session, run)["rows"]
    assert len(rows) == 2
    by = {r["name"]: r for r in rows}
    assert by["Kaveri Hospital"]["verified"] and by["Kaveri Hospital"]["reason"] is None
    unverified = [r for r in rows if not r["verified"]]
    assert unverified and all(r["reason"] for r in unverified)


async def test_a_site_that_only_mentions_the_kind_is_kept_as_unverified_not_dropped(general_run, session) -> None:
    mentions = org("vagueclinic.in", "Vague Medical Trust", "Our group supports community hospital programmes across Tamil Nadu.")
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(mentions), FakeSearch(urls([mentions])))
    rows = progress.snapshot(session, run)["rows"]
    assert len(rows) == 1 and rows[0]["name"]


# ---- the contact page and the one extra search ----------------------------------------------------------


QUIET = FILLER.replace("Call +91 44 2345 6789.", "")


class WithContactPage(FakeWeb):
    def __init__(self, *sites, pages):
        super().__init__(*sites)
        self.pages, self.read = pages, []

    async def read_page(self, url):
        self.read.append(url)
        if url not in self.pages:
            raise FetchError("no such page")
        return self.pages[url]


class Searcher(FakeSearch):
    def __init__(self, first, contact):
        super().__init__(first)
        self.contact, self.queries = contact, []

    async def search(self, query, page):
        self.queries.append(query)
        return self.contact if query.startswith("site:") else self.urls


async def test_a_site_with_no_contact_on_its_home_page_is_found_through_one_extra_search(general_run, session) -> None:
    quiet = org("quiet.in", "Quiet Hospital", "We are a hospital.", body=QUIET)
    page = Page("https://quiet.in/reach-us", "Reach us at admissions@quiet.in or call +91 44 2345 6789.", ("admissions@quiet.in",), ())
    web = WithContactPage(quiet, pages={page.url: page})
    search = Searcher(["https://quiet.in/"], [page.url])
    run = await general_run(SearchBrief(what="hospitals"), web, search)
    assert any(q == "site:quiet.in contact" for q in search.queries) and web.read == [page.url]
    row = session.scalars(select(m.CompanyFound).where(m.CompanyFound.run_id == run.id)).one()
    emails = row.extra["contacts"]["emails"]
    assert emails[0]["value"] == "admissions@quiet.in" and emails[0]["source_url"] == page.url


async def test_nothing_is_guessed_when_even_that_finds_no_contact(general_run, session) -> None:
    quiet = org("quiet.in", "Quiet Hospital", "We are a hospital.", body=QUIET)
    run = await general_run(SearchBrief(what="hospitals"), WithContactPage(quiet, pages={}), Searcher(["https://quiet.in/"], []))
    row = session.scalars(select(m.CompanyFound).where(m.CompanyFound.run_id == run.id)).one()
    assert row.extra["contacts"] == {"emails": [], "phones": []} and row.extra["fields"]["email"]["value"] is None
    assert "quiet.in" not in str(progress.snapshot(session, run)["rows"][0]["email"] or "")


# ---- no map, no distance search ------------------------------------------------------------------------


def test_no_overpass_or_openstreetmap_code_or_text_remains() -> None:
    words = re.compile("|".join(["over" + "pass", "open" + "street" + "map", "nomin" + "atim", r"\bosm\b", "osm_", "local" + "map"]), re.I)
    skip = {"node_modules", ".venv", "__pycache__", "dist", ".git", "tests"}
    hits = []
    for base in ("services/research-agent/app", "frontend/src", "infra", "shared", "scripts"):
        path = ROOT / base
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file() and not skip & set(p.parts)]
        for f in files:
            if f.suffix not in {".py", ".ts", ".tsx", ".yml", ".yaml", ".json", ".md", ".sh", ".example", ""} or f.name.endswith(".test.tsx"):
                continue
            if "tests" in f.parts or f.name == "styles.css":
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            if words.search(text):
                hits.append(str(f.relative_to(ROOT)))
    assert hits == [], hits


# ---- reading the query ---------------------------------------------------------------------------------


class NeverCalled:
    name, model = "x", "x"

    async def complete(self, **kw):
        raise AssertionError("the model must not be asked for a message that already says what and where")

    async def ping(self):
        return None


def reply_for(text):
    seen = {}

    def order_reply(order):
        seen.update(order)
        return {"summary": "ok"}

    reader = ModelReader(NeverCalled(), order_reply=order_reply, websites=lambda t: [])

    async def go():
        from pydantic import BaseModel

        class Out(BaseModel):
            summary: str

        return await reader.complete(system="", messages=[{"role": "user", "content": text}], schema=Out, max_tokens=300)

    asyncio.run(go())
    return seen


@pytest.mark.parametrize("text", ["IT companies in guindy, chennai", "collect the IT company data for guindy in chennai"])
def test_it_companies_in_guindy_chennai_is_read_in_code_with_no_city_question(text) -> None:
    order = reply_for(text)
    assert order["what"].startswith("it compan") and order["area"] == "Guindy" and order["city"] == "Chennai"
    assert "limit" not in order  # the default of 10 is applied and announced by the kit


# ---- secrets --------------------------------------------------------------------------------------------


def test_the_candidates_endpoint_exposes_no_secret(rig) -> None:  # noqa: F811
    client, engine, _ = rig
    make_run(engine, status="completed", stage="prepare")
    with Session(engine) as s:
        s.add(m.ResearchCandidate(run_id=2, url="https://a.in/", domain="a.in", stage="verify", status="dropped", drop_reason="x"))
        s.commit()
    body = client.get("/runs/2/candidates?stage=verify&reason=x").text
    assert "a.in" in body and "sk-" not in body and "api_key" not in body.lower()
    assert client.get("/runs/999/candidates").status_code == 404
