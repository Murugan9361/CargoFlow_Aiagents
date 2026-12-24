"""Research submits its Verified rows to Outreach. A submission is not an approval: nothing is drafted, scheduled,
routed or sent for it until a person approves it here (POST /submissions/{run}/approve, signed in through the
gateway, which sets the x-user header). Fakes only: the template writer, a recording mailer, sqlite."""

import asyncio
import importlib.util
import time
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from app import models as m
from app.services import crm, pipeline, scheduling, sending
from app.services.common import Conflict, contact_blockers, runtime_settings
from app.services.runner import Runner
from cargoflow_shared.db import utcnow
from conftest import SETTINGS, add_prospect, research_event, sent
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.orm import Session

CONFIRM = {"confirm": True}
PERSON = {"x-user": "priya@cargoflow.in"}
REPO = Path(__file__).resolve().parents[3]
MIGRATION = REPO / "services" / "outreach-agent" / "migrations" / "versions" / "0014_submission_approval.py"


def submission_event(n: int = 1, run_id: int = 5, **body: Any) -> dict[str, Any]:
    """A hand-off as the Research Agent submits a Verified row: pending approval, nobody has approved it."""
    site = f"hospital{run_id}-{n}.co.in"
    lead = {
        "organisation": f"Madurai Hospital {n}" if run_id == 5 else f"Run {run_id} Hospital {n}",
        "organisation_type": "hospitals", "city": "Madurai", "place": "Madurai", "country": "IN",
        "website": f"https://{site}", "email": f"info@{site}", "phone": f"+91 452 400 {1000 + n}",
        "emails": [{"kind": "role", "value": f"info@{site}",
                    "evidence": {"source_url": f"https://{site}/contact", "fetched_at": "2026-12-23T07:00:00Z"}}],
        "phones": [{"value": f"+91 452 400 {1000 + n}",
                    "evidence": {"source_url": f"https://{site}/about", "fetched_at": "2026-12-23T07:01:00Z"}}],
        "sources": [{"url": f"https://{site}/contact", "fetched_at": "2026-12-23T07:00:00Z"}],
        "run_id": run_id, "approved_by": None, "approved_at": None, "approval_status": "pending_approval",
        "submitted_by": "research-agent", "submitted_at": "2026-12-23T08:00:00", "run_title": "Hospitals in Madurai",
        "company_id": 100 * run_id + n, "idempotency_key": f"research-lead:{100 * run_id + n}",
    } | body  # fmt: skip
    return research_event(n, **lead) | {"handoff_id": f"h-{run_id}-{n}", "lead_id": f"R-{run_id}-{n}"}


def submit(runner: Runner, *events: dict[str, Any]) -> None:
    for event in events:
        asyncio.run(runner.on_pass(event, None))


def wait_for_drafts(client: TestClient) -> dict[str, Any]:
    job: dict[str, Any] = {}
    for _ in range(300):
        job = client.get("/drafts/generate").json()
        if job["state"] == "done":
            return job
        time.sleep(0.05)
    raise AssertionError(f"drafting did not finish: {job}")


def approve(client: TestClient, run_id: int = 5, headers: dict[str, str] | None = PERSON, **body: Any) -> Any:
    return client.post(f"/submissions/{run_id}/approve", json={**CONFIRM, **body}, headers=headers or {})


def statuses(session: Session) -> dict[str, str]:
    session.expire_all()
    return {p.company_name: p.approval_status for p in session.scalars(select(m.Prospect))}


def count(session: Session, model: Any) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(model)) or 0


# ---- a submission is stored and not drafted ---------------------------------------------------------------------


async def test_a_pending_submission_is_stored_and_nothing_is_drafted(runner: Runner, session: Session) -> None:
    await runner.on_pass(submission_event(1), "cid-1")
    p = session.scalar(select(m.Prospect))
    assert p is not None and p.company_name == "Madurai Hospital 1"
    assert (p.approval_status, p.submitted_by, p.research_run_id, p.run_title) == (
        "pending_approval", "research-agent", 5, "Hospitals in Madurai")  # fmt: skip
    assert p.submitted_at is not None and p.approved_by is None and p.approved_at is None
    assert p.intake_status == "valid"  # a good lead; it just has not been approved by a person
    assert count(session, m.Email) == 0 and runner.draft_job == {"state": "idle"}
    assert count(session, m.OutboxEvent) == 0  # no "draft ready" event
    assert not session.scalars(select(m.Activity).where(m.Activity.action.like("email.%"))).all()
    assert runner.draft_candidates() == [] and await runner.process_pending() == []
    assert sending.send_next(runner.engine, runner.settings, runner.mailer) in (0, None)  # nothing in the send queue
    assert await runner.draft(p.id) is None and count(session, m.Email) == 0  # not even when asked directly


async def test_the_old_research_approved_event_still_drafts_as_before(runner: Runner, session: Session) -> None:
    await runner.on_pass(research_event(7, organisation="City Hospital", run_id=9), None)
    p = session.scalar(select(m.Prospect))
    assert p is not None
    assert (p.approval_status, p.approved_by, p.research_run_id) == ("approved", "owner", 9)
    assert p.approved_at is not None and p.submitted_by is None
    assert [(e.kind, e.status) for e in p.emails] == [("initial", "pending_approval")]


async def test_the_run_title_falls_back_to_type_and_city(runner: Runner, session: Session) -> None:
    await runner.on_pass(submission_event(1, run_title=None), None)
    p = session.scalar(select(m.Prospect))
    assert p is not None and p.run_title == "Hospitals in Madurai"


async def test_a_redelivered_submission_makes_no_second_lead(runner: Runner, session: Session) -> None:
    event = submission_event(1)
    await runner.on_pass(event, None)
    await runner.on_pass(event, None)
    assert count(session, m.Prospect) == 1 and statuses(session) == {"Madurai Hospital 1": "pending_approval"}


# ---- nothing is drafted, routed or sent for a lead that is not approved -----------------------------------------


async def test_a_pending_lead_is_never_a_draft_candidate_or_eligible(runner: Runner, session: Session) -> None:
    await runner.on_pass(submission_event(1), None)
    approved = add_prospect(session, company_name="Approved Clinic", email="care@approvedclinic.co.in")
    pending = session.scalar(select(m.Prospect).where(m.Prospect.approval_status == "pending_approval"))
    assert pending is not None
    assert runner.draft_candidates() == [approved.id] and runner.draft_candidates([pending.id]) == []
    assert await runner.process_pending() != [] and count(session, m.Email) == 1  # only the approved lead
    assert "awaiting approval in the Outreach Agent" in contact_blockers(session, pending)
    assert not [b for b in contact_blockers(session, approved) if "approval" in b]
    pending.approval_status = "rejected"
    session.commit()
    assert "was rejected" in " ".join(contact_blockers(session, pending))


def test_draft_all_and_draft_one_skip_a_pending_lead(client: TestClient, runner: Runner, session: Session) -> None:
    submit(runner, submission_event(1))
    ok = add_prospect(session, company_name="Approved Clinic", email="care@approvedclinic.co.in")
    pending_id = session.scalar(select(m.Prospect.id).where(m.Prospect.approval_status == "pending_approval"))
    assert client.post("/drafts/generate", json={**CONFIRM, "lead_ids": [pending_id]}).json()["total"] == 0
    wait_for_drafts(client)
    assert client.post("/drafts/generate", json=CONFIRM).json()["total"] == 1  # the approved one only
    wait_for_drafts(client)
    r = client.post(f"/leads/{pending_id}/draft", json=CONFIRM)
    assert r.status_code == 422 and "awaiting approval" in r.json()["detail"]
    assert [e.prospect_id for e in session.scalars(select(m.Email))] == [ok.id]


def test_a_pending_lead_cannot_be_routed_to_whatsapp_or_handoff(client: TestClient, runner: Runner,
                                                                session: Session) -> None:
    submit(runner, submission_event(1))
    pid = session.scalar(select(m.Prospect.id))
    for path in ("/whatsapp", "/handoff"):
        r = client.post(path, json={**CONFIRM, "lead_ids": [pid]})
        assert r.status_code == 200 and r.json()["routed"] == [], path
        assert "awaiting approval" in r.json()["blocked"][0]["reason"], path
    assert count(session, m.Handoff) == 2  # recorded as blocked rows (the later choice cancels the earlier one)
    assert {h.status for h in session.scalars(select(m.Handoff))} <= {"blocked", "cancelled"}  # nothing is delivered


async def test_automation_never_drafts_a_follow_up_for_a_lead_that_is_not_approved(engine: Engine, session: Session,
                                                                                   runner: Runner) -> None:
    lead = sent(engine, session, days_ago=40, email_permission=True)
    cfg = runtime_settings(session, SETTINGS)
    cfg.reengagement_enabled = True
    lead.approval_status = "pending_approval"
    session.commit()
    done = await runner.tick(utcnow())
    session.expire_all()
    assert done["drafted_scheduled"] == 0 and len(session.get_one(m.Prospect, lead.id).emails) == 1
    assert scheduling.plan_reengagement(session, SETTINGS, utcnow()) == []
    lead.response_status, lead.follow_up_at = m.ResponseStatus.FOLLOW_UP_LATER, utcnow()
    session.commit()
    cfg.followup_enabled = True
    session.commit()
    assert scheduling.plan_follow_ups(session, SETTINGS, utcnow()) == []


def test_the_pipeline_shows_a_pending_lead_as_awaiting_approval(client: TestClient, runner: Runner) -> None:
    submit(runner, submission_event(1), submission_event(2))
    rows = client.get("/leads").json()
    assert {r["approval_status"] for r in rows} == {"pending_approval"}
    assert {r["stage_label"] for r in rows} == {"Awaiting approval"} and {r["stage"] for r in rows} == {"leads"}
    first = rows[0]
    assert (first["approved_by"], first["approved_at"], first["submitted_by"], first["research_run_id"]) == (
        None, None, "research-agent", 5)  # fmt: skip
    assert first["submitted_at"] == "2026-12-23T08:00:00Z"
    detail = client.get(f"/leads/{first['id']}").json()
    assert detail["approval_status"] == "pending_approval" and detail["research_run_id"] == 5
    assert "awaiting approval in the Outreach Agent" in detail["blockers"]
    assert detail["origin_line"] == "From Research run 5, submitted by research-agent on 23 Dec"


def test_the_research_inbox_lists_a_pending_submission_as_awaiting_approval(client: TestClient, runner: Runner,
                                                                           session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    add_prospect(session, company_name="Approved Clinic", email="care@approvedclinic.co.in")
    box = client.get("/research-inbox").json()
    assert box["leads"] == 3 and box["awaiting_approval"] == 2
    assert box["undrafted"] == 1  # the lead a person already approved; a pending one is not "waiting for a draft"
    assert {"run_id": 5, "leads": 2, "awaiting": 2, "title": "Hospitals in Madurai"} in box["submissions"]


# ---- approval needs a signed-in person ------------------------------------------------------------------------------


def test_approve_without_a_signed_in_person_is_refused_and_changes_nothing(client: TestClient, runner: Runner,
                                                                           session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    for headers in ({}, {"x-user": ""}, {"x-user": "   "}):
        r = client.post("/submissions/5/approve", json=CONFIRM, headers=headers)
        assert r.status_code == 401 and r.json() == {"detail": "Approving needs a signed-in person."}, headers
        r = client.post("/submissions/5/reject", json=CONFIRM, headers=headers)
        assert r.status_code == 401, headers
    assert set(statuses(session).values()) == {"pending_approval"} and count(session, m.Email) == 0
    assert client.get("/drafts/generate").json() == {"state": "idle"}
    assert not session.scalars(select(m.Activity).where(m.Activity.action.like("submission.%"))).all()


def test_approve_and_reject_need_confirm_true(client: TestClient, runner: Runner, session: Session) -> None:
    submit(runner, submission_event(1))
    for body in ({}, {"confirm": False}, {"lead_ids": [1]}):
        assert client.post("/submissions/5/approve", json=body, headers=PERSON).status_code == 422, body
        assert client.post("/submissions/5/reject", json=body, headers=PERSON).status_code == 422, body
    assert set(statuses(session).values()) == {"pending_approval"} and count(session, m.Email) == 0


def test_an_unknown_run_is_404(client: TestClient) -> None:
    assert client.get("/submissions/99").status_code == 404
    assert approve(client, 99).status_code == 404
    assert client.post("/submissions/99/reject", json=CONFIRM, headers=PERSON).status_code == 404


# ---- approval: who, when, which leads, and drafting for exactly those ----------------------------------------------


def test_approve_records_the_person_flips_only_pending_leads_and_drafts_only_those(client: TestClient, runner: Runner,
                                                                                    session: Session) -> None:
    submit(runner, *(submission_event(n) for n in (1, 2, 3)), submission_event(1, run_id=6))  # run 6 is another run
    ids = {p.company_name: p.id for p in session.scalars(select(m.Prospect).where(m.Prospect.research_run_id == 5))}
    other_run = session.scalar(select(m.Prospect.id).where(m.Prospect.research_run_id == 6))
    third = ids["Madurai Hospital 3"]
    # one lead of the run was already rejected by a person
    assert client.post("/submissions/5/reject", json={**CONFIRM, "lead_ids": [third], "reason": "not a fit"},
                       headers=PERSON).json()["rejected"] == [third]

    r = approve(client, 5, actor="chat panel")
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["approved"]) == sorted([ids["Madurai Hospital 1"], ids["Madurai Hospital 2"]])
    assert body["skipped"] == [{"id": third, "why": "was rejected"}] and body["already"] == 0
    assert body["approved_by"] == "priya@cargoflow.in" and body["approved_at"].endswith("Z")
    assert body["run_id"] == 5 and body["state"] == "approved"
    assert set(body["drafting"]) == {"state", "total", "written", "needs_review", "skipped"}
    assert body["drafting"]["total"] == 2

    job = wait_for_drafts(client)
    assert job["total"] == 2 and job["written"] == 2  # drafting started for exactly the approved leads
    session.expire_all()
    by_name = {p.company_name: p for p in session.scalars(select(m.Prospect))}
    for name in ("Madurai Hospital 1", "Madurai Hospital 2"):
        p = by_name[name]
        assert (p.approval_status, p.approved_by) == ("approved", "priya@cargoflow.in") and p.approved_at is not None
        assert [(e.kind, e.status) for e in p.emails] == [("initial", "pending_approval")]  # a draft, never sent
    assert by_name["Madurai Hospital 3"].approval_status == "rejected" and by_name["Madurai Hospital 3"].emails == []
    assert session.get_one(m.Prospect, other_run).approval_status == "pending_approval"  # another run: untouched
    assert session.get_one(m.Prospect, other_run).emails == []
    # one activity per approved lead, who approved it, and one audit entry for the whole approval
    notes = list(session.scalars(select(m.Activity).where(m.Activity.action == "submission.approved")))
    assert sorted(a.prospect_id for a in notes) == sorted(body["approved"]) and {a.actor for a in notes} == {"priya@cargoflow.in"}
    assert all(a.detail["run_id"] == 5 and a.detail["via"] == "chat panel" for a in notes)
    [audit] = session.scalars(select(m.Activity).where(m.Activity.action == "submission.run_approved")).all()
    assert audit.prospect_id is None and audit.detail["approved"] == 2 and audit.detail["by"] == "priya@cargoflow.in"
    # nothing is sent: the drafts wait for a person to approve each one
    assert count(session, m.EmailEvent) == 0 and not [e for e in session.scalars(select(m.Email)) if e.sent_at]


def test_approve_only_the_chosen_leads(client: TestClient, runner: Runner, session: Session) -> None:
    submit(runner, *(submission_event(n) for n in (1, 2, 3)), submission_event(1, run_id=6))
    ids = [p.id for p in session.scalars(select(m.Prospect).order_by(m.Prospect.id))]
    foreign = ids[3]
    r = approve(client, 5, lead_ids=[ids[0], foreign, 9999])
    body = r.json()
    assert body["approved"] == [ids[0]] and body["state"] == "partly_approved"
    assert {(s["id"], s["why"]) for s in body["skipped"]} == {(foreign, "not part of this run"), (9999, "not part of this run")}
    wait_for_drafts(client)
    session.expire_all()
    assert [p.approval_status for p in session.scalars(select(m.Prospect).order_by(m.Prospect.id))] == [
        "approved", "pending_approval", "pending_approval", "pending_approval"]
    assert [e.prospect_id for e in session.scalars(select(m.Email))] == [ids[0]]


def test_approving_twice_approves_nothing_new_and_starts_no_second_job(client: TestClient, runner: Runner,
                                                                       session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    first = approve(client).json()
    assert len(first["approved"]) == 2
    wait_for_drafts(client)
    started = client.get("/drafts/generate").json()["started_at"]
    again = approve(client).json()
    assert again["approved"] == [] and again["already"] == 2 and again["state"] == "approved"
    assert {s["why"] for s in again["skipped"]} == {"already approved"}
    assert again["approved_by"] == "priya@cargoflow.in"
    assert client.get("/drafts/generate").json()["started_at"] == started  # no second draft job
    assert count(session, m.Email) == 2
    assert len(list(session.scalars(select(m.Activity).where(m.Activity.action == "submission.approved")))) == 2
    # a different person approving a lead that is already approved does not take the approval over
    other = approve(client, headers={"x-user": "someone.else@cargoflow.in"}).json()
    assert other["approved"] == [] and other["approved_by"] == "priya@cargoflow.in"


def test_a_lead_with_an_invalid_email_or_a_duplicate_is_not_approved(client: TestClient, runner: Runner,
                                                                     session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2, email="not-an-email", emails=[]),
           submission_event(3, email=None, emails=[], phone="+91 452 400 9999",
                            phones=[{"value": "+91 452 400 9999", "evidence": {"source_url": "https://h3.co.in/c"}}]),
           submission_event(4, email="info@hospital5-1.co.in"))  # same address as lead 1: a duplicate
    body = approve(client).json()
    why = {s["id"]: s["why"] for s in body["skipped"]}
    ids = {p.company_name: p.id for p in session.scalars(select(m.Prospect))}
    assert body["approved"] == [ids["Madurai Hospital 1"]]
    assert why[ids["Madurai Hospital 2"]] == "email invalid"
    assert why[ids["Madurai Hospital 3"]] == "no email (phone only)"
    assert why[ids["Madurai Hospital 4"]].startswith("duplicate of lead")
    wait_for_drafts(client)
    assert body["state"] == "partly_approved"
    # the person can reject what cannot be emailed
    r = client.post("/submissions/5/reject", json=CONFIRM, headers=PERSON).json()
    assert sorted(r["rejected"]) == sorted(i for n, i in ids.items() if n != "Madurai Hospital 1")
    assert r["state"] == "approved"


def test_approving_while_drafting_runs_records_the_approval_and_drafts_later(client: TestClient, runner: Runner,
                                                                              session: Session) -> None:
    submit(runner, submission_event(1))
    runner.draft_job = {"state": "running", "total": 1, "done": 0, "written": 0, "needs_review": 0, "skipped": []}
    r = approve(client)
    assert r.status_code == 200 and len(r.json()["approved"]) == 1  # the approval is recorded, not refused
    assert r.json()["drafting"]["state"] == "running"
    assert statuses(session) == {"Madurai Hospital 1": "approved"} and count(session, m.Email) == 0
    runner.draft_job = {"state": "idle"}
    assert len(asyncio.run(runner.process_pending())) == 1  # the scheduler loop picks it up
    assert count(session, m.Email) == 1


async def test_a_queued_approval_is_drafted_when_the_running_job_finishes(runner: Runner, session: Session,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    first = add_prospect(session, company_name="First Clinic", email="a@firstclinic.co.in")
    second = add_prospect(session, company_name="Second Clinic", email="b@secondclinic.co.in")
    gate, real_write = asyncio.Event(), crm.write

    async def slow(prospect: m.Prospect, provider: Any) -> Any:
        await gate.wait()
        return await real_write(prospect, provider)

    monkeypatch.setattr(crm, "write", slow)
    runner.start_draft_all([first.id], "tester")
    assert runner.draft_job["state"] == "running"
    with pytest.raises(Conflict, match="already running"):
        runner.start_draft_all([second.id], "tester")  # the plain "Draft all" still refuses
    queued = runner.start_draft_all([second.id], "tester", queue=True)
    assert queued["state"] == "running" and count(session, m.Email) == 0
    gate.set()
    for _ in range(300):
        if runner.draft_job["state"] == "done" and not runner._draft_queue:
            break
        await asyncio.sleep(0.02)
    assert runner.draft_job["state"] == "done"
    assert sorted(e.prospect_id for e in session.scalars(select(m.Email))) == [first.id, second.id]


# ---- reject ------------------------------------------------------------------------------------------------------


def test_reject_marks_pending_leads_rejected_and_they_are_never_drafted(client: TestClient, runner: Runner,
                                                                         session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    ids = [p.id for p in session.scalars(select(m.Prospect).order_by(m.Prospect.id))]
    r = client.post("/submissions/5/reject", json={**CONFIRM, "lead_ids": [ids[0]], "reason": "closed down"},
                    headers=PERSON)
    assert r.status_code == 200 and r.json() == {"run_id": 5, "rejected": [ids[0]], "skipped": [],
                                                 "state": "awaiting_approval"}
    note = session.scalar(select(m.Activity).where(m.Activity.action == "submission.rejected"))
    assert note is not None and note.prospect_id == ids[0] and note.actor == "priya@cargoflow.in"
    assert note.detail["reason"] == "closed down"
    again = client.post("/submissions/5/reject", json={**CONFIRM, "lead_ids": [ids[0]]}, headers=PERSON).json()
    assert again["rejected"] == [] and again["skipped"] == [{"id": ids[0], "why": "was rejected"}]
    body = approve(client).json()
    assert body["approved"] == [ids[1]] and {"id": ids[0], "why": "was rejected"} in body["skipped"]
    wait_for_drafts(client)
    assert [e.prospect_id for e in session.scalars(select(m.Email))] == [ids[1]]
    # an approved lead cannot be rejected afterwards
    late = client.post("/submissions/5/reject", json=CONFIRM, headers=PERSON).json()
    assert late["rejected"] == [] and {"id": ids[1], "why": "already approved"} in late["skipped"]


def test_rejecting_every_lead_makes_the_submission_rejected(client: TestClient, runner: Runner) -> None:
    submit(runner, submission_event(1), submission_event(2))
    assert client.post("/submissions/5/reject", json=CONFIRM, headers=PERSON).json()["state"] == "rejected"
    sub = client.get("/submissions/5").json()
    assert (sub["state"], sub["awaiting"], sub["rejected"], sub["approved"]) == ("rejected", 0, 2, 0)
    assert approve(client).json()["approved"] == []


# ---- resubmission ----------------------------------------------------------------------------------------------------


def resubmission(n: int, run_id: int = 5, k: int = 1, reason: str = "the contact page was updated") -> dict[str, Any]:
    base = submission_event(n, run_id)
    return base | {"handoff_id": f"{base['handoff_id']}-resubmit-{k}", "payload": base["payload"] | {
        "idempotency_key": f"{base['payload']['idempotency_key']}:resubmit-{k}", "resubmit_reason": reason}}


def notes(session: Session) -> list[m.Activity]:
    session.expire_all()
    return list(session.scalars(select(m.Activity).where(m.Activity.action == "submission.resubmitted")))


def test_resubmitting_a_pending_lead_keeps_it_pending_and_adds_no_duplicate(runner: Runner, session: Session) -> None:
    submit(runner, submission_event(1), resubmission(1))
    assert count(session, m.Prospect) == 1 and statuses(session) == {"Madurai Hospital 1": "pending_approval"}
    [note] = notes(session)
    assert note.detail["text"] == "resubmitted: the contact page was updated" and note.prospect_id is not None
    submit(runner, resubmission(1))  # the same resubmission delivered again is noted once
    assert len(notes(session)) == 1 and count(session, m.Prospect) == 1


def test_resubmitting_an_approved_or_rejected_lead_changes_nothing_but_adds_a_note(client: TestClient, runner: Runner,
                                                                                   session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    ids = [p.id for p in session.scalars(select(m.Prospect).order_by(m.Prospect.id))]
    client.post("/submissions/5/reject", json={**CONFIRM, "lead_ids": [ids[1]]}, headers=PERSON)
    approve(client)
    wait_for_drafts(client)
    session.expire_all()
    approved_at = session.get_one(m.Prospect, ids[0]).approved_at
    emails_before = count(session, m.Email)
    submit(runner, resubmission(1, k=1, reason="new phone"), resubmission(2, k=1, reason="new address"))
    assert count(session, m.Prospect) == 2 and count(session, m.Email) == emails_before
    assert statuses(session) == {"Madurai Hospital 1": "approved", "Madurai Hospital 2": "rejected"}
    assert session.get_one(m.Prospect, ids[0]).approved_at == approved_at
    assert sorted(n.detail["text"] for n in notes(session)) == ["resubmitted: new address", "resubmitted: new phone"]
    assert client.get("/drafts/generate").json()["state"] == "done"


# ---- GET /submissions ------------------------------------------------------------------------------------------------

LEAD_KEYS = {"id", "company_name", "email", "phone", "website", "approval_status", "evidence", "email_source",
             "phone_source", "intake_status", "draft_status"}
SUBMISSION_KEYS = {"run_id", "title", "organisation_type", "place", "submitted_by", "submitted_at", "total", "awaiting",
                   "approved", "rejected", "with_email", "phone_only", "state", "approved_by", "approved_at", "drafting",
                   "leads"}


def phone_only(n: int, run_id: int = 5) -> dict[str, Any]:
    return submission_event(n, run_id, email=None, emails=[], phone=f"+91 452 400 77{n}",
                            phones=[{"value": f"+91 452 400 77{n}",
                                     "evidence": {"source_url": f"https://phone{n}.co.in/c", "fetched_at": "2026-12-23T07:30:00Z"}}],
                            sources=[{"url": f"https://phone{n}.co.in/c", "fetched_at": "2026-12-23T07:30:00Z"}])  # fmt: skip


def test_the_submissions_list_has_the_agreed_shape(client: TestClient, runner: Runner, session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2), phone_only(3), submission_event(1, run_id=6,
           run_title="Clinics in Chennai", organisation_type="clinics", city="Chennai", place="Chennai",
           submitted_at="2026-12-24T08:00:00"))  # fmt: skip
    add_prospect(session, company_name="Approved in Research", email="care@approvedclinic.co.in")  # not a submission
    listing = client.get("/submissions").json()
    assert list(listing) == ["submissions"] and [s["run_id"] for s in listing["submissions"]] == [6, 5]  # newest first
    sub = client.get("/submissions/5").json()
    assert set(sub) == SUBMISSION_KEYS
    assert sub["title"] == "Hospitals in Madurai" and sub["organisation_type"] == "hospitals" and sub["place"] == "Madurai"
    assert (sub["submitted_by"], sub["submitted_at"]) == ("research-agent", "2026-12-23T08:00:00Z")
    assert (sub["total"], sub["awaiting"], sub["approved"], sub["rejected"]) == (3, 3, 0, 0)
    assert (sub["with_email"], sub["phone_only"], sub["state"]) == (2, 1, "awaiting_approval")
    assert (sub["approved_by"], sub["approved_at"]) == (None, None)
    assert sub["drafting"] == {"state": "idle", "total": 0, "written": 0, "needs_review": 0, "skipped": 0}
    first, _, third = sub["leads"]
    assert set(first) == LEAD_KEYS
    assert first["company_name"] == "Madurai Hospital 1" and first["email"] == "info@hospital5-1.co.in"
    assert first["approval_status"] == "pending_approval" and first["intake_status"] == "valid"
    assert first["draft_status"] == "none"
    assert first["evidence"] == [{"url": "https://hospital5-1.co.in/contact", "fetched_at": "2026-12-23T07:00:00Z"},
                                 {"url": "https://hospital5-1.co.in/about", "fetched_at": "2026-12-23T07:01:00Z"}]
    assert first["email_source"] == {"url": "https://hospital5-1.co.in/contact", "fetched_at": "2026-12-23T07:00:00Z"}
    assert first["phone_source"] == {"url": "https://hospital5-1.co.in/about", "fetched_at": "2026-12-23T07:01:00Z"}
    assert third["email"] is None and third["phone"] and third["email_source"] is None and third["phone_source"]
    assert third["intake_status"] == "incomplete"
    assert client.get("/submissions/6").json()["title"] == "Clinics in Chennai"


def test_the_submission_follows_approval_and_drafting(client: TestClient, runner: Runner) -> None:
    submit(runner, submission_event(1), submission_event(2), submission_event(3))
    ids = [row["id"] for row in client.get("/submissions/5").json()["leads"]]
    approve(client, lead_ids=ids[:2])
    wait_for_drafts(client)
    sub = client.get("/submissions/5").json()
    assert (sub["state"], sub["awaiting"], sub["approved"]) == ("partly_approved", 1, 2)
    assert sub["approved_by"] == "priya@cargoflow.in" and sub["approved_at"].endswith("Z")
    # a nameless organisation always gets "confirm the greeting" from the writer: needs_review is that flag, counted
    assert sub["drafting"] == {"state": "done", "total": 2, "written": 2, "needs_review": 2, "skipped": 0}
    assert [lead["draft_status"] for lead in sub["leads"]] == ["pending_approval", "pending_approval", "none"]
    approve(client)
    wait_for_drafts(client)
    sub = client.get("/submissions/5").json()
    assert (sub["state"], sub["drafting"]["total"], sub["drafting"]["written"]) == ("approved", 3, 3)


def test_the_drafting_counts_come_from_the_database(client: TestClient, runner: Runner, session: Session) -> None:
    submit(runner, submission_event(1), submission_event(2))
    approve(client)
    wait_for_drafts(client)
    runner.draft_job = {"state": "idle"}  # as after a restart: the in-memory job is gone
    sub = client.get("/submissions/5").json()
    assert sub["drafting"]["written"] == 2 and sub["drafting"]["total"] == 2 and sub["drafting"]["state"] == "done"
    assert sub["drafting"]["needs_review"] == 2  # the writer flags a draft with no contact name for a person to check
    email = session.scalars(select(m.Email)).first()
    assert email is not None
    email.meta = {**(email.meta or {}), "check": "ok", "review_note": None}  # that person checked the greeting
    session.commit()
    assert client.get("/submissions/5").json()["drafting"]["needs_review"] == 1


def test_a_sent_lead_shows_as_sent(client: TestClient, runner: Runner, session: Session, engine: Engine) -> None:
    submit(runner, submission_event(1))
    approve(client)
    wait_for_drafts(client)
    email = session.scalars(select(m.Email)).one()
    email.status = "smtp_accepted"
    session.commit()
    assert client.get("/submissions/5").json()["leads"][0]["draft_status"] == "sent"


def test_there_is_no_submission_for_an_old_style_approved_lead(client: TestClient, session: Session) -> None:
    add_prospect(session)
    assert client.get("/submissions").json() == {"submissions": []}
    assert client.get("/submissions/7").status_code == 404


# ---- the migration ----------------------------------------------------------------------------------------------------


def migration() -> Any:
    spec = importlib.util.spec_from_file_location("migration_0014", MIGRATION)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def run_migration(engine: Engine, step: str) -> None:
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(migration(), step)()


def legacy_lead(conn: sa.Connection, n: int, origin: dict[str, Any] | None) -> None:
    now = utcnow()
    prospects = sa.Table("prospects", sa.MetaData(), autoload_with=conn)
    values: dict[str, Any] = dict(
        id=n, company_name=f"Legacy {n}", email=f"l{n}@legacy.co.in", sector="Healthcare", sector_source="research",
        lead_source="research_agent:web", whatsapp_permission=False, raw_research={}, intake_status="valid",
        validation_errors=[], response_status="none", qualification_status="not_qualified", wants_whatsapp=False,
        reengage_attempts=0, last_activity_at=now, created_at=now, updated_at=now)  # fmt: skip
    if origin is not None:
        values["research_origin"] = origin
    conn.execute(prospects.insert().values(**values))


def test_migration_0014_backfills_existing_leads_as_approved(engine: Engine) -> None:
    run_migration(engine, "downgrade")  # the database as it was before 0014
    assert not {"approval_status", "approved_by", "research_run_id", "run_title"} & {
        c["name"] for c in inspect(engine).get_columns("prospects")}
    approved_origin = {"source": "research", "handoff_id": "h-1", "run_id": 73, "approved_by": "owner",
                       "approved_at": "2026-12-23T09:00:00", "approval_status": "approved", "idempotency_key": "k1"}
    pending_origin = {"source": "research", "handoff_id": "h-2", "run_id": 74, "approval_status": "pending_approval",
                      "submitted_by": "research-agent", "submitted_at": "2026-12-23T10:00:00", "idempotency_key": "k2"}
    with engine.begin() as conn:
        legacy_lead(conn, 1, approved_origin)
        legacy_lead(conn, 2, pending_origin)
        legacy_lead(conn, 3, None)  # no origin at all: still approved, nothing is invented
        legacy_lead(conn, 4, {"source": "research", "handoff_id": "h-4", "uncertain": True})  # a partial origin
    run_migration(engine, "upgrade")
    with engine.connect() as conn:
        rows = {r.id: r for r in conn.execute(text(
            "select id, approval_status, approved_by, approved_at, submitted_by, research_run_id, run_title "
            "from prospects order by id"))}
        indexes = {i["name"] for i in inspect(conn).get_indexes("prospects")}
    assert {"ix_prospects_approval_status", "ix_prospects_research_run_id"} <= indexes
    assert [rows[i].approval_status for i in (1, 2, 3, 4)] == ["approved", "pending_approval", "approved", "approved"]
    assert [rows[i].research_run_id for i in (1, 2, 3, 4)] == [73, 74, None, None]
    assert rows[1].approved_by == "owner" and rows[1].approved_at is not None and rows[1].submitted_by is None
    assert rows[2].submitted_by == "research-agent" and rows[2].approved_by is None
    assert rows[3].approved_by is None and rows[3].run_title is None
    with Session(engine) as session:  # and the ORM reads the upgraded rows
        assert [p.approval_status for p in session.scalars(select(m.Prospect).order_by(m.Prospect.id))] == [
            "approved", "pending_approval", "approved", "approved"]


def test_a_lead_created_after_the_migration_defaults_to_approved(session: Session) -> None:
    p = add_prospect(session)
    assert p.approval_status == "approved" and pipeline.stage(p) == "leads"
