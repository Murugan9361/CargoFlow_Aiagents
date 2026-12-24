"""The 11-tab pipeline API: intake, CRM drafts and their checks, paced sending, mailbox events and views.

Nothing here opens a network connection: SMTP is a recording fake and the mailbox is an in-memory fake.
"""

import random
import time
from dataclasses import replace
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from app import models as m
from app.services import crm, inbox, pipeline, responses, sending
from app.services.common import email_hash, is_unsubscribed
from app.services.runner import Runner
from cargoflow_shared.db import utcnow
from conftest import SETTINGS, RecordingMailer, add_prospect, real, research_event, sending_on
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

CONFIRM = {"confirm": True}


def school(session: Session, **kw: Any) -> m.Prospect:
    base = dict(
        prospect_id="S-1",
        company_name="Sunrise Matriculation School",
        contact_name="Anitha Raman",
        contact_role="Principal",
        email="anitha@sunrisetest.in",
        sector="School",
        location="Chennai",
        research_summary=None,
    )
    return add_prospect(session, **(base | kw))


def drafted(session: Session, **kw: Any) -> m.Email:
    p = school(session, **kw)
    email = crm.save(session, p, crm.template(p), "tester")
    session.commit()
    return email


def sent_for_real(engine: Engine, session: Session, **kw: Any) -> m.Email:
    """Approved and accepted by (fake) SMTP, so bounces and replies apply to it."""
    email = drafted(session, **kw)
    crm.approve(session, email.id, "tester", real())
    session.commit()
    assert sending.send_one(engine, real(), RecordingMailer(), email.id) == 1
    session.expire_all()
    return session.get_one(m.Email, email.id)


# ---- intake ---------------------------------------------------------------------------------------------


async def test_research_leads_are_checked_for_duplicates_missing_email_and_suppression(
    client: TestClient, session: Session, runner: Runner
) -> None:
    session.add(m.Unsubscribe(hash=email_hash("optout@lotustest.in") or "", source="manual"))
    session.commit()
    rows = [
        (1, dict(organisation="Sunrise School", organisation_type="School", city="Chennai", email="anitha@sunrisetest.in")),
        (2, dict(organisation="Sunrise School", organisation_type="School", city="Chennai", email="anitha@sunrisetest.in")),
        (3, dict(organisation="Lotus Public School", organisation_type="School", city="Madurai", email="optout@lotustest.in")),
        (4, dict(organisation="Pixelforge Technologies", organisation_type="IT", city="Bengaluru", email=None, emails=[],
                 phone="+91 99860 31274", phones=[{"kind": "main", "value": "+91 99860 31274",
                                                    "evidence": {"source_url": "https://lotustest.example/contact"}}])),
    ]  # fmt: skip
    for n, body in rows:
        await runner.on_pass(research_event(n, **body), None)
    leads = client.get("/leads").json()
    by_name = {}
    for lead in leads:
        by_name.setdefault(lead["organisation"], []).append(lead)
    assert len(leads) == 4 and len(by_name["Sunrise School"]) == 2
    assert sorted(x["intake"] for x in by_name["Sunrise School"]) == ["Duplicate", "Valid"]
    assert by_name["Lotus Public School"][0]["suppressed"] is True  # an opted-out address is never drafted
    pixel = by_name["Pixelforge Technologies"][0]
    assert pixel["intake"] == "Invalid" and pixel["sector"] == "IT"
    assert pixel["research"]["source"] == "Research Agent" and pixel["research"]["run_id"] == 7
    assert [a.action for a in session.scalars(select(m.Activity).where(m.Activity.action == "lead.rejected"))] == []


# ---- drafts -----------------------------------------------------------------------------------------------


def test_template_draft_passes_every_server_check(session: Session) -> None:
    p = school(session)
    d = crm.template(p)
    assert crm.check(d.subject, d.body, p) == []
    assert crm.MIN_WORDS <= crm.word_count(d.body) <= crm.MAX_WORDS and len(d.subject.split()) < 8
    assert d.body.endswith("\n".join(crm.CLOSING_LINES))
    assert d.meta["check"] == "ok" and d.meta["personalization_level"] == "High"
    assert set(d.meta["facts_used"]) == {"name", "designation", "organisation", "city"}


def test_a_lead_without_designation_needs_review(session: Session) -> None:
    p = school(session, contact_role=None)
    d = crm.template(p)
    assert d.meta["check"] == "needs_review" and "designation" in d.meta["review_note"]
    assert crm.check(d.subject, d.body, p) == []  # the text itself passes; the reviewer confirms the greeting


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda b: b.replace("Team CargoFlow", "Team"), "closing lines"),
        (lambda b: b.split("\n\n")[0] + "\n\n" + "\n".join(crm.CLOSING_LINES), "words"),
        (lambda b: b.replace("Would", "For just Rs 999 a month, would"), "price"),
        (lambda b: b.replace("Would", "Over 400 schools use it. Would"), "numbers"),
    ],
)
def test_check_catches_broken_drafts(session: Session, change: Any, expected: str) -> None:
    p = school(session)
    d = crm.template(p)
    assert any(expected in x for x in crm.check(d.subject, change(d.body), p))


def test_subject_must_be_under_eight_words(session: Session) -> None:
    p = school(session)
    d = crm.template(p)
    assert crm.check("One two three four five six seven eight", d.body, p)


def test_draft_all_runs_in_the_background_and_lists_the_drafts(client: TestClient, session: Session) -> None:
    school(session)
    school(
        session,
        prospect_id="S-2",
        company_name="Greenfield Engineering College",
        contact_name="Karthik S",
        contact_role="Dean, Admissions",
        email="karthik@greenfieldtest.in",
        sector="College",
        location="Coimbatore",
    )
    r = client.post("/drafts/generate", json=CONFIRM)
    assert r.status_code == 202 and r.json()["total"] == 2
    for _ in range(50):
        job = client.get("/drafts/generate").json()
        if job["state"] == "done":
            break
        time.sleep(0.05)
    assert job["state"] == "done" and job["written"] == 2 and job["writer"] == "template"
    rows = client.get("/drafts").json()
    assert [r["status"] for r in rows] == ["ok", "ok"] and all(
        r["email_status"] == "pending_approval" for r in rows
    )
    assert rows[1]["subject"] == "Student enquiries at Greenfield Engineering College"
    assert client.post("/drafts/generate", json=CONFIRM).json()["total"] == 2  # unsent drafts are rewritten
    for _ in range(100):  # let the second job finish before the database is closed
        if client.get("/drafts/generate").json()["state"] == "done":
            break
        time.sleep(0.05)


def test_a_failing_edit_is_saved_but_cannot_be_approved(client: TestClient, session: Session) -> None:
    email = drafted(session)
    r = client.put(
        f"/drafts/{email.id}", json={**CONFIRM, "subject": email.subject, "body": "Dear Anitha, hello."}
    )
    assert r.status_code == 200 and r.json()["status"] == "needs_review" and r.json()["problems"]
    r = client.post("/drafts/approve", json={**CONFIRM, "email_ids": [email.id]})
    assert r.json()["approved"] == [] and "Cannot approve" in r.json()["refused"][0]["reason"]
    r = client.put(f"/drafts/{email.id}", json={**CONFIRM, "subject": email.subject, "body": email.body})
    assert r.json()["status"] == "ok"
    r = client.post("/drafts/approve", json={**CONFIRM, "email_ids": [email.id], "actor": "priya@cargoflow.in"})
    assert r.status_code == 200 and r.json()["approved"] == [email.id]
    row = next(d for d in client.get("/drafts").json() if d["id"] == email.id)
    assert row["email_status"] == "approved" and row["approved_by"] == "owner (priya@cargoflow.in)" and row["approved_at"]


def test_batch_approve_queues_the_passing_drafts_of_one_sector(client: TestClient, session: Session) -> None:
    good = drafted(session)
    bad = drafted(
        session, prospect_id="S-3", company_name="Bright Future School", email="arun@brightfuturetest.in"
    )
    bad.body = "Too short."
    session.commit()
    out = client.post("/batches/School/approve", json=CONFIRM).json()
    assert out["approved"] == [good.id] and out["refused"][0]["email_id"] == bad.id
    assert client.post("/batches/Nowhere/approve", json=CONFIRM).status_code == 404


# ---- sending ------------------------------------------------------------------------------------------------


def test_paced_queue_sends_one_at_a_time_with_a_gap_and_honours_pause(
    engine: Engine, session: Session
) -> None:
    first = drafted(session)
    second = drafted(
        session, prospect_id="S-2", company_name="Lotus Public School", email="meena@lotustest.in"
    )
    settings = real()
    for e in (first, second):
        crm.approve(session, e.id, "tester", settings)
    session.commit()
    t0, mailer = utcnow(), RecordingMailer()
    assert sending.send_next(engine, SETTINGS, mailer, t0, random.Random(1)) == 0  # sending off: nothing goes out
    assert mailer.sent == []
    assert sending.send_next(engine, settings, mailer, t0, random.Random(1)) == 1
    assert sending.send_next(engine, settings, mailer, t0 + timedelta(seconds=10)) == 0  # inside the gap
    with Session(engine) as s:
        gap = (s.get_one(m.OutreachSettings, 1).next_send_at - t0).total_seconds()
        assert 30 <= gap <= 120
        sending.set_paused(s, settings, True, "tester")
        s.commit()
    assert sending.send_next(engine, settings, mailer, t0 + timedelta(seconds=200)) == 0  # paused
    with Session(engine) as s:
        sending.set_paused(s, settings, False, "tester")
        s.commit()
    assert sending.send_next(engine, settings, mailer, t0 + timedelta(seconds=200)) == 1
    assert (
        sending.send_next(engine, replace(settings, daily_limit=2), mailer, t0 + timedelta(seconds=999)) == 0
    )


def test_an_email_with_a_message_id_is_never_sent_again(engine: Engine, session: Session) -> None:
    email = drafted(session)
    crm.approve(session, email.id, "tester", real())
    email.smtp_message_id, email.mode = "<already@sent>", "smtp"
    session.commit()
    mailer = RecordingMailer()
    assert sending.send_one(engine, real(), mailer, email.id) == 0 and mailer.sent == []


def test_crm_email_gets_no_second_footer_and_a_tracked_link_when_configured(
    engine: Engine, session: Session
) -> None:
    email = drafted(session)
    settings = replace(
        SETTINGS,
        tracking_base_url="https://t.example",
        tracking_secret="s3cret-xyz",
        product_url="https://cargoflow.example/crm",
    )
    out = sending.build_email(settings, email.prospect, email)
    assert "unsubscribe" not in out.text and out.text.endswith("Team CargoFlow")
    token = sending.click_token(settings, email.id)
    assert f"https://t.example/track/c/{token}" in out.text
    assert sending.click_email_id(settings, token) == email.id
    assert sending.click_email_id(settings, token[:-2] + "xx") is None


def test_send_test_goes_only_to_the_test_address(
    client: TestClient, session: Session, runner: Runner
) -> None:
    email = drafted(session)
    r = client.post("/send/test", json={**CONFIRM, "email_id": email.id})
    # Sending is off: the test email is not sent either, and the answer says so instead of pretending.
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["mode"] == "off"
    assert r.json()["message"].startswith("Not connected: sending is off")
    mailer = sending_on(client)
    r = client.post("/send/test", json={**CONFIRM, "email_id": email.id})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["to"] == SETTINGS.smtp_from_email
    assert [o.to for o in mailer.sent] == [SETTINGS.smtp_from_email]  # only the test address, never the lead
    session.expire_all()
    assert session.get_one(m.Email, email.id).status == "pending_approval"  # the draft itself is untouched


def test_pause_and_resume_endpoints(client: TestClient) -> None:
    assert client.get("/send-queue").json()["settings"]["state"] == "sending is off: no email provider is connected"
    sending_on(client)
    assert client.post("/send/pause", json=CONFIRM).json()["paused"] is True
    assert client.get("/send-queue").json()["settings"]["state"] == "paused"
    assert client.post("/send/resume", json=CONFIRM).json()["paused"] is False


# ---- mailbox ------------------------------------------------------------------------------------------------


def dsn(original_id: str, status: str = "5.1.1") -> bytes:
    msg = EmailMessage()
    msg["From"] = "Mail Delivery System <mailer-daemon@mx.test>"
    msg["Subject"] = "Undelivered Mail Returned to Sender"
    msg["Content-Type"] = 'multipart/report; report-type=delivery-status; boundary="b"'
    body = (
        "--b\nContent-Type: text/plain\n\nDelivery failed.\n\n"
        "--b\nContent-Type: message/delivery-status\n\n"
        f"Final-Recipient: rfc822; anitha@sunrisetest.in\nAction: failed\nStatus: {status}\n"
        "Diagnostic-Code: smtp; 550 5.1.1 user unknown\n\n"
        f"--b\nContent-Type: text/rfc822-headers\n\nMessage-ID: {original_id}\nSubject: x\n\n--b--\n"
    )
    return msg.as_bytes().split(b"\n\n", 1)[0] + b"\n\n" + body.encode()


def reply(text: str, in_reply_to: str, sender: str = "anitha@sunrisetest.in", **headers: str) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "outreach@cargoflow.in", "Re: hello"
    msg["In-Reply-To"] = in_reply_to
    for k, v in headers.items():
        msg[k.replace("_", "-")] = v
    msg.set_content(text)
    return msg.as_bytes()


class FakeMailbox:
    def __init__(self, messages: list[bytes]) -> None:
        self.messages = [(str(i).encode(), raw) for i, raw in enumerate(messages, 1)]
        self.seen: list[bytes] = []

    def __enter__(self) -> "FakeMailbox":
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def unseen(self, since: Any = None) -> list[tuple[bytes, bytes]]:
        return [x for x in self.messages if x[0] not in self.seen]

    def mark_seen(self, uid: bytes) -> None:
        self.seen.append(uid)


def test_parse_tells_bounces_auto_replies_and_replies_apart() -> None:
    b = inbox.parse(dsn("<abc@cargoflow.in>"))
    assert (b.kind, b.bounce_kind, b.bounce_code, b.bounce_reason) == (
        "bounce",
        "hard",
        "5.1.1",
        "Mailbox not found",
    )
    assert "<abc@cargoflow.in>" in b.refs and b.bounce_recipient == "anitha@sunrisetest.in"
    assert inbox.parse(dsn("<abc@cargoflow.in>", "4.2.2")).bounce_kind == "soft"
    assert inbox.parse(reply("I am away", "<abc@x>", Auto_Submitted="auto-replied")).kind == "auto_reply"
    assert (
        inbox.parse(reply("Out of office until Monday", "<abc@x>")).kind == "reply"
    )  # body alone is not a cue
    assert inbox.parse(reply("Yes please, a demo", "<abc@x>")).kind == "reply"


async def test_hard_bounce_suppresses_and_stops(engine: Engine, session: Session, runner: Runner) -> None:
    email = sent_for_real(engine, session)
    box = FakeMailbox([dsn(email.smtp_message_id or "")])
    out = await runner.poll_inbox(box)  # type: ignore[arg-type]
    assert out["processed"] == 1 and box.seen == [b"1"]
    session.expire_all()
    e = session.get_one(m.Email, email.id)
    assert e.status == "bounced" and is_unsubscribed(session, "anitha@sunrisetest.in")
    [row] = pipeline.bounced(session)
    assert (
        row["type"] == "hard" and "5.1.1" in row["code"] and row["action"] == "Suppressed, sequence stopped"
    )


async def test_auto_reply_is_not_a_reply(engine: Engine, session: Session, runner: Runner) -> None:
    email = sent_for_real(engine, session)
    box = FakeMailbox([reply("Away until 2 January.", email.smtp_message_id or "", X_Autoreply="yes")])
    await runner.poll_inbox(box)  # type: ignore[arg-type]
    session.expire_all()
    p = session.get_one(m.Prospect, email.prospect_id)
    assert p.responses == [] and pipeline.outcome(p) == "no_reply"
    assert pipeline.no_reply(session, SETTINGS)[0]["note"] == "Auto-reply only"


async def test_stop_reply_suppresses_and_questions_go_to_whatsapp_only_with_consent(
    engine: Engine, session: Session, runner: Runner
) -> None:
    stop = sent_for_real(engine, session)
    asks = sent_for_real(
        engine,
        session,
        prospect_id="S-2",
        company_name="Crescent Women's College",
        contact_name="Fatima Noor",
        email="fatima@crescenttest.in",
        sector="College",
    )
    noconsent = sent_for_real(
        engine,
        session,
        prospect_id="S-3",
        company_name="Lotus Public School",
        contact_name="Meena Iyer",
        email="meena@lotustest.in",
    )
    box = FakeMailbox(
        [
            reply("STOP", stop.smtp_message_id or ""),
            reply(
                "Does this work with our portal? My number is 94440 58213, WhatsApp is fine.",
                asks.smtp_message_id or "",
                sender="fatima@crescenttest.in",
            ),
            reply(
                "Not sure we need this, can you explain more?",
                noconsent.smtp_message_id or "",
                sender="meena@lotustest.in",
            ),
        ]
    )
    await runner.poll_inbox(box)  # type: ignore[arg-type]
    session.expire_all()
    assert session.get_one(m.Prospect, stop.prospect_id).response_status == "unsubscribed"
    assert is_unsubscribed(session, "anitha@sunrisetest.in")
    viewed = {v["lead_id"]: v for v in pipeline.viewed(session)}
    assert (
        viewed[stop.prospect_id]["customer"] == "Not interested" and viewed[stop.prospect_id]["sequence"] == "stopped"
    )
    leads = {r["id"]: r for r in pipeline.leads(session)}
    assert leads[asks.prospect_id]["customer"] == "Little ok" and leads[asks.prospect_id]["stage"] == "whatsapp"
    assert asks.prospect_id not in viewed  # one stage tab per lead: it is in WhatsApp, not Viewed
    wa = {w["lead_id"]: w for w in pipeline.whatsapp(session, SETTINGS)}
    assert wa[asks.prospect_id]["eligible"] and "AI assistant" in wa[asks.prospect_id]["message"]
    assert wa[asks.prospect_id]["message"].count("\n1. ") == 1 and "3. " in wa[asks.prospect_id]["message"]
    assert not wa[noconsent.prospect_id]["eligible"] and wa[noconsent.prospect_id]["message"] is None


async def test_ok_reply_gets_a_handoff_brief_with_salesperson_and_countdown(
    engine: Engine, session: Session, runner: Runner
) -> None:
    email = sent_for_real(engine, session)
    await runner.poll_inbox(FakeMailbox([reply("Yes, we'd like a demo on Thursday.", email.smtp_message_id or "")]))  # type: ignore[arg-type]
    session.expire_all()
    settings = replace(SETTINGS, salespeople=("Priya Sharma",))
    [brief] = pipeline.handoff(session, settings)
    assert brief["salesperson"] == "Priya Sharma" and "demo" in brief["next_step"] and brief["due_at"]
    assert "Principal, Sunrise Matriculation School, Chennai" in brief["who"]
    types = [e["type"] for e in pipeline.events(session, SETTINGS)]
    assert types[0] == "sent" and "demo request" in types


def test_click_link_records_a_click_and_the_lead_is_little_ok(
    client: TestClient, engine: Engine, session: Session, runner: Runner
) -> None:
    email = sent_for_real(engine, session)
    runner.settings = replace(
        runner.settings,
        tracking_base_url="https://t.example",
        tracking_secret="k-123456",
        product_url="https://cargoflow.example/crm",
    )
    r = client.get(f"/track/c/{sending.click_token(runner.settings, email.id)}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://cargoflow.example/crm"
    session.expire_all()
    p = session.get_one(m.Prospect, email.prospect_id)
    assert pipeline.customer(p) == "Little ok" and pipeline.route(p) == "whatsapp" and pipeline.stage(p) == "whatsapp"
    assert {h.target: h.status for h in p.handoffs} == {"whatsapp": "blocked"}  # no consent: Email only
    assert client.get("/track/c/1.forged", follow_redirects=False).status_code == 302  # no event, no error


def test_a_bare_stop_reply_unsubscribes() -> None:
    assert responses.classify("Stop.").status == "unsubscribed"
    assert responses.classify("Please stop").status == "unsubscribed"
    assert responses.classify("Do stop by our office for a demo").status != "unsubscribed"


def test_business_hours_countdown() -> None:
    # Sunday 20 Dec 2026, 12:00 IST -> Monday 09:15 IST (03:45 UTC).
    assert pipeline.due_at(datetime(2026, 12, 20, 6, 30), SETTINGS) == datetime(2026, 12, 21, 3, 45)
    # Saturday 17:55 IST -> 5 minutes today, 10 on Monday: 09:10 IST.
    assert pipeline.due_at(datetime(2026, 12, 19, 12, 25), SETTINGS) == datetime(2026, 12, 21, 3, 40)
    # Tuesday 10:00 IST -> 10:15 IST.
    assert pipeline.due_at(datetime(2026, 12, 22, 4, 30), SETTINGS) == datetime(2026, 12, 22, 4, 45)
