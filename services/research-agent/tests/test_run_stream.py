"""Step 1 of the Research -> Outreach flow: the run, its five stages, its event stream and the chat link."""

import json

import pytest
from cargoflow_shared.agent_kit import current_chat_session
from sqlalchemy.orm import Session
from test_real_flow import chat, give_key, make_run, say, search, session_id  # noqa: F401
from test_review_handoff import rig  # noqa: F401

from app import models as m
from app.kit import kit
from app.services import progress

STAGES = ["query", "discover", "verify", "review", "outreach"]


def states(**values) -> list[str]:
    return [s["state"] for s in progress.stages(m.ResearchRun(**values), {})]


# ---- stage 1: the user's query -------------------------------------------------------------------


def test_the_stages_are_exactly_the_five_of_the_flow(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="running", stage=None)
    with Session(engine) as s:
        snap = progress.snapshot(s, s.get(m.ResearchRun, 2))
    assert [x["key"] for x in snap["stages"]] == STAGES
    assert [x["name"] for x in snap["stages"]] == ["User query", "Discover", "Verify", "Review", "Outreach"]


def test_the_query_stage_is_done_the_moment_the_run_exists(rig) -> None:
    assert states(status="running", stage=None)[0] == "done"
    assert states(status="running", stage=None) == ["done", "running", "pending", "pending", "pending"]


def test_stages_move_pending_running_done_or_failed(rig) -> None:
    assert states(status="running", stage="websites") == ["done", "done", "running", "pending", "pending"]
    assert states(status="running", stage="dedupe") == ["done", "done", "done", "running", "pending"]
    assert states(status="failed", stage="verify") == ["done", "done", "failed", "pending", "pending"]
    assert states(status="failed", stage="discover") == ["done", "failed", "pending", "pending", "pending"]
    assert states(status="completed", stage="prepare") == ["done", "done", "done", "done", "pending"]


def test_every_stage_carries_its_own_counts(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="completed", stage="prepare")
    with Session(engine) as s:
        snap = progress.snapshot(s, s.get(m.ResearchRun, 2))
    by = {x["key"]: x["counts"] for x in snap["stages"]}
    assert by["query"]["requested"] == 10  # the default, because the query gave no number
    assert set(by) == set(STAGES) and all(isinstance(v, int) for c in by.values() for v in c.values())


def test_the_snapshot_names_the_query_for_the_left_header(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="running", stage="discover")
    with Session(engine) as s:
        snap = progress.snapshot(s, s.get(m.ResearchRun, 2))
    assert snap["query"] == {
        "title": "Hospitals in Chennai", "organisation_type": "hospitals", "place": None, "city": "Chennai", "country": None,
        "country_name": None, "region": None, "world": False, "ranking": None, "radius_km": None, "count": 10,
        "count_defaulted": True, "asked": None, "local_terms": [], "language": None, "corrected": [],
        "require": [],  # the filters asked for (email, phone, contact), shown as a tag
    }


def test_get_run_returns_the_snapshot_and_404_for_an_unknown_run(rig) -> None:
    client, engine, _ = rig
    make_run(engine, status="running", stage="discover")
    body = client.get("/runs/2").json()
    assert body["run_id"] == 2 and [s["key"] for s in body["stages"]] == STAGES
    assert client.get("/runs/404").status_code == 404


# ---- the events ----------------------------------------------------------------------------------


def types(events) -> list[str]:
    return [e[0] for e in events]


def test_a_new_run_starts_with_run_started_then_the_query_stage(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="running", stage=None)
    with Session(engine) as s:
        cur = progress.snapshot(s, s.get(m.ResearchRun, 2))
    events = progress.diff(None, cur)
    assert types(events)[:4] == ["run.started", "stage.started", "stage.done", "stage.started"]
    assert events[1][1]["stage"] == "query" and events[3][1]["stage"] == "discover"


def test_only_what_changed_is_sent_and_every_event_type_exists(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="running", stage="discover")
    with Session(engine) as s:
        before = progress.snapshot(s, s.get(m.ResearchRun, 2))
        run = s.get(m.ResearchRun, 2)
        run.stage = "websites"
        s.commit()
        after = progress.snapshot(s, run)
        assert types(progress.diff(before, before)) == []
        assert types(progress.diff(before, after)) == ["stage.done", "stage.started"]
        run.status, run.stage = "failed", "websites"
        run.alert = "Search was unavailable."
        s.commit()
        failed = progress.snapshot(s, run)
        assert types(progress.diff(after, failed)) == ["stage.failed", "gate.updated", "run.finished"]
        assert progress.diff(after, failed)[0][1]["reason"] == "Search was unavailable."
    assert set(progress.EVENT_TYPES) == {
        "run.started", "stage.started", "stage.progress", "row.added", "row.updated", "stage.done", "stage.failed",
        "run.finished", "gate.updated",
    }


def test_rows_are_announced_as_they_are_added_and_when_they_change(rig) -> None:
    client, engine, _ = rig
    with Session(engine) as s:
        before = progress.snapshot(s, s.get(m.ResearchRun, 1))
    empty = {**before, "rows": [], "stages": [{**x, "counts": {k: 0 for k in x["counts"]}} for x in before["stages"]]}
    added = progress.diff(empty, before)
    assert types(added).count("row.added") == len(before["rows"]) > 0
    changed = {**before, "rows": [{**before["rows"][0], "verified": not before["rows"][0]["verified"]}, *before["rows"][1:]]}
    assert [t for t in types(progress.diff(before, changed))] == ["row.updated"]


def parse(body: str) -> list[tuple[str, dict, str]]:
    out = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((fields["event"], json.loads(fields["data"]), fields.get("id", "")))
    return out


def test_the_stream_sends_typed_numbered_events_and_ends_with_run_finished(rig) -> None:
    client, engine, _ = rig
    make_run(engine, status="completed", stage="prepare")
    events = parse(client.get("/runs/2/events").text)
    assert events[0][0] == "run.started" and events[-1][0] == "run.finished"
    assert [e[2] for e in events] == [str(i) for i in range(1, len(events) + 1)]
    assert {e[1]["run_id"] for e in events} == {2}
    assert client.get("/runs/99/events").status_code == 404


def test_a_reload_gets_the_same_state_back_from_the_stream_and_from_get_run(rig) -> None:
    client, engine, _ = rig
    make_run(engine, status="completed", stage="prepare")
    first, second = client.get("/runs/2/events").text, client.get("/runs/2/events").text
    assert first == second
    done = {e[1]["stage"] for e in parse(first) if e[0] == "stage.done"}
    live = {s["key"] for s in client.get("/runs/2").json()["stages"] if s["state"] == "done"}
    assert done == live


# ---- the run belongs to its chat session ---------------------------------------------------------


def test_a_run_remembers_the_chat_session_that_started_it(rig) -> None:
    client, engine, _ = rig
    runner = client.app.state.runner
    token = current_chat_session.set("session-a")
    try:
        run = runner._create_run("chat", None, {"what": "colleges", "city": "Chennai"})
    finally:
        current_chat_session.reset(token)
    assert run.session_id == "session-a"
    assert [r["id"] for r in client.get("/runs", params={"session": "session-a"}).json()] == [run.id]


def test_a_new_chat_session_has_no_run(rig) -> None:
    client, engine, _ = rig
    make_run(engine, status="running", session_id="session-a")
    assert client.get("/runs", params={"session": "session-b"}).json() == []
    assert [r["id"] for r in client.get("/runs", params={"session": "session-a"}).json()] == [2]


# ---- the chat is the work order ------------------------------------------------------------------


def test_a_place_with_no_city_gets_one_short_question_and_no_run(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="colleges", place="Adyar", missing=["city"]))
    body = say(client, session_id(client), "Colleges near Adyar")
    assert "Which city is Adyar in?" in body and "How many" not in body and not started


def test_no_count_means_ten_and_the_chat_says_so(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="colleges", city="Chennai", missing=["count"]))
    body = say(client, session_id(client), "find colleges in Chennai")
    assert [(c, b.what, b.limit) for c, b in started] == [("Chennai", "colleges", 10)]
    assert "10" in body and "default" in body.lower()


def test_a_number_the_owner_gave_is_not_called_a_default(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="colleges", city="Chennai", count=5))
    body = say(client, session_id(client), "find 5 colleges in Chennai")
    assert started[0][1].limit == 5 and "default" not in body.lower()


def test_without_a_key_nothing_starts(chat) -> None:
    client, mp, started = chat
    body = say(client, session_id(client), "find 5 colleges in Chennai")
    assert "No API key set for the Research Agent" in body and not started


def test_the_chat_of_a_past_run_comes_from_its_session(chat) -> None:
    client, mp, started = chat
    give_key(client, mp, search(organisation_type="colleges", place="Adyar", missing=["city"]),
             search(organisation_type="colleges", city="Chennai", count=5))
    sid = session_id(client)
    say(client, sid, "Colleges near Adyar")
    say(client, sid, "find 5 colleges in Chennai")
    with Session(kit.engine) as s:
        s.add(m.ResearchRun(id=9, trigger="chat", adapter_mode="web", session_id=sid))
        s.commit()
    lines = client.get("/runs/9/chat").json()
    assert [l["role"] for l in lines][:2] == ["user", "assistant"] and lines[0]["content"] == "Colleges near Adyar"


def test_discover_counts_candidates_while_the_run_is_still_going(rig) -> None:
    _, engine, _ = rig
    make_run(engine, status="running", stage="websites", report={"found": [{"name": "a"}, {"name": "b"}, {"name": "c"}]})
    with Session(engine) as s:
        for name in "abc":
            s.add(m.ResearchCandidate(run_id=2, url=f"https://{name}.in/", domain=f"{name}.in", stage="discover", status="found"))
        s.commit()
        snap = progress.snapshot(s, s.get(m.ResearchRun, 2))
    assert [x["counts"]["found"] for x in snap["stages"] if x["key"] == "discover"] == [3]


def test_the_outreach_stage_waits_for_a_person_and_is_done_once_every_lead_was_decided(rig) -> None:
    client, engine, _ = rig
    outreach = lambda: next(x for x in client.get("/runs/1").json()["stages"] if x["key"] == "outreach")  # noqa: E731
    first = outreach()
    assert first["state"] == "waiting" and first["note"].startswith("Waiting for your approval")
    assert first["counts"]["ready"] == 3
    assert client.post("/results/1/approve").status_code == 200
    second = outreach()
    assert second["counts"]["approved"] == second["counts"]["sent"] == 1 and second["counts"]["ready"] == 2
