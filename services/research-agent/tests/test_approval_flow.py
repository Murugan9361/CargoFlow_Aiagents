"""The approval click end to end, in the Research Agent: who approved, where approval happens, the batch buttons, the words
the chat and the page use, the contact table without a model, and the CSV only the signed-in admin can download.

Fake models, fake websites and a fake Redis are used here, in tests only."""
import csv
import dataclasses
import io
import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_approval_gate import say, sent, state, waiting  # noqa: F401
from test_chatbot import FILLER, bot, org, orgs, searched, urls  # noqa: F401
from test_large_runs import small_batches  # noqa: F401
from test_review_handoff import published

from app import actor, approvalmode, modelerr, modelstate
from app import models as m
from app.kit import kit
from app.services import contact_table, gate

ASHA = {"x-user": "asha@example.com"}
FETCHED = "2026-12-22T06:00:00+00:00"


def stamped(*sites):
    """The real fetcher stamps every page with the time it was read; the test sites are given the same."""
    return [dataclasses.replace(s, pages=tuple(dataclasses.replace(p, fetched_at=FETCHED) for p in s.pages)) for s in sites]


def keep_settings_in(w) -> None:
    """The settings are kept in Redis: give this service the test's fake one."""
    w.client.app.state.runner._redis = w.redis


def audit(w, action):
    with Session(w.engine) as s:
        return [a for a in s.scalars(select(kit.m.AuditLog)) if a.action == action]


# ---- who approved ----------------------------------------------------------------------------------------------------


def test_the_event_names_the_person_who_signed_in_and_not_a_fixed_word(waiting) -> None:
    w = waiting
    done = w.client.post("/runs/1/approve", json={"company_ids": [1]}, headers=ASHA)
    assert done.status_code == 200
    (event,) = published(w.client, w.redis)
    payload = event["payload"]
    assert payload["approved_by"] == "asha@example.com" and payload["approval_status"] == "approved"
    assert payload["approved_at"] and payload["run_id"] == 1 and payload["correlation_id"]
    assert payload["idempotency_key"] == "research-lead:1"
    assert audit(w, "run.approved")[0].actor == "asha@example.com"
    assert w.client.get("/runs/1/gate").json()["approved_by"] == "asha@example.com"


def test_a_call_that_did_not_come_through_the_gateway_is_recorded_as_owner(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/approve", json={"company_ids": [2]})
    (event,) = published(w.client, w.redis)
    assert event["payload"]["approved_by"] == "owner"


def test_the_chat_records_the_person_too(waiting) -> None:
    w = waiting
    body = w.client.post(f"/chat/sessions/{w.sid}/messages", json={"content": "approve all"}, headers=ASHA).text
    assert "event: result" in body
    assert {p["approved_by"] for p in (e["payload"] for e in published(w.client, w.redis))} == {"asha@example.com"}


def test_the_login_in_the_header_is_cleaned_and_cut() -> None:
    assert actor.clean("  bob\n\x00 ") == "bob" and actor.clean("") == "owner" and actor.clean(None) == "owner"
    assert len(actor.clean("x" * 500)) == 64


# ---- where approval happens ------------------------------------------------------------------------------------------


def test_where_approval_happens_is_a_saved_setting_with_two_values(waiting) -> None:
    w = waiting
    keep_settings_in(w)
    assert w.client.get("/settings").json()["approval_where"] == "research"
    put = w.client.put("/settings", json={"enabled": True, "approval_where": "outreach"}, headers=ASHA)
    assert put.status_code == 200 and put.json()["approval_where"] == "outreach"
    assert w.client.get("/settings").json()["approval_where"] == "outreach"
    assert w.client.put("/settings", json={"enabled": True, "approval_where": "somewhere"}).status_code == 422
    w.client.put("/settings", json={"enabled": True})  # a save that does not mention it leaves it
    assert w.client.get("/settings").json()["approval_where"] == "outreach"
    assert audit(w, "settings.approval_where")[0].actor == "asha@example.com"

    runner = w.client.app.state.runner
    approvalmode.reset()  # a restart: the page's choice is read back from Redis
    w.client.portal.call(approvalmode.load, w.redis, runner.prefix)
    assert approvalmode.where() == "outreach"


def test_in_the_outreach_agent_the_rows_are_sent_as_submissions_to_be_approved_there(waiting) -> None:
    w = waiting
    keep_settings_in(w)
    w.client.put("/settings", json={"enabled": True, "approval_where": "outreach"})
    done = w.client.post("/runs/1/approve", json={"company_ids": [1, 2]}, headers=ASHA)
    assert done.status_code == 200 and "for approval there" in done.json()["message"]
    payloads = [e["payload"] for e in published(w.client, w.redis)]
    assert len(payloads) == 2
    for p in payloads:
        assert p["approval_status"] == "pending_approval" and p["submitted_by"] == "asha@example.com" and p["submitted_at"]
        assert p["approved_by"] is None and p["approved_at"] is None  # nobody has approved them yet
        assert p["verified"] is True and p["sources"] and p["run_title"]
    assert state(w) == "awaiting_approval" and w.client.get("/runs/1/gate").json()["ready"] == 1  # row 3 was not chosen
    again = w.client.post("/runs/1/approve", json={"company_ids": [1, 2]})
    assert again.status_code in (200, 409) and len(published(w.client, w.redis)) == 2  # a second click adds nothing


def test_in_the_outreach_agent_a_phone_only_row_is_approved_here_because_there_is_no_email_to_approve(waiting) -> None:
    w = waiting
    keep_settings_in(w)
    with Session(w.engine) as s:  # row 3 has a phone and no email
        row = s.get(m.CompanyFound, 3)
        fields = dict(row.extra["fields"])
        fields["email"] = {"status": "not_found", "value": None, "source_url": None}
        fields["phone"] = {"status": "verified", "value": "+914422334455", "source_url": "https://example.in/contact"}
        row.extra = {**row.extra, "fields": fields}
        s.commit()
    w.client.put("/settings", json={"enabled": True, "approval_where": "outreach"})
    assert w.client.post("/runs/1/approve", json={"company_ids": [1, 3]}, headers=ASHA).status_code == 200
    by_lead = {e["lead_id"]: e["payload"] for e in published(w.client, w.redis)}
    assert by_lead["R-1"]["approval_status"] == "pending_approval"  # an email row waits for Outreach's approval
    assert by_lead["R-3"]["approval_status"] == "approved" and by_lead["R-3"]["approved_by"] == "asha@example.com"
    assert by_lead["R-3"]["email"] is None and by_lead["R-3"]["phone"] == "+914422334455"


def test_in_the_research_agent_nothing_is_marked_pending(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/approve", json={"company_ids": [1]}, headers=ASHA)
    (event,) = published(w.client, w.redis)
    assert event["payload"]["approval_status"] == "approved" and event["payload"].get("submitted_by") is None


# ---- the words ---------------------------------------------------------------------------------------------------------


def test_the_sent_message_is_the_one_the_brief_asks_for_when_outreach_is_online(waiting, monkeypatch) -> None:
    w = waiting

    async def online() -> bool:
        return True

    monkeypatch.setattr(kit, "outreach_online", online)
    text = say(w, "approve all")["text"]
    assert text == ("Sent 3 to the Outreach Agent. Drafts will appear there. "
                    "Nothing is emailed until you approve the drafts.")


def test_the_offline_message_says_queued_and_not_sent(waiting) -> None:
    text = say(waiting, "approve all")["text"]
    assert text.startswith("Approved 3. Outreach is offline: 3 queued.") and "Nothing is emailed until you approve" in text


def test_the_card_says_how_many_are_ready_with_email_and_phone_only(waiting) -> None:
    w = waiting
    with Session(w.engine) as s:  # row 3 has a phone and no email
        row = s.get(m.CompanyFound, 3)
        fields = dict(row.extra["fields"])
        fields["email"] = {"status": "not_found", "value": None, "source_url": None}
        fields["phone"] = {"status": "verified", "value": "+914422334455", "source_url": "https://example.in/contact"}
        row.extra = {**row.extra, "fields": fields}
        s.commit()
    gate_view = w.client.get("/runs/1/gate").json()
    assert (gate_view["ready"], gate_view["with_email"], gate_view["phone_only"]) == (3, 2, 1)
    said = say(w, "what happens next?")
    assert "3 hospitals are ready: 2 with email, 1 phone only." in said["text"] and "waiting for your approval" in said["text"]
    labels = [b["label"] for b in said["payload"]["suggestions"]]
    assert labels == ["Approve all 3", "Review and untick", "Not now"] and sent(w) == []


def test_approve_with_nothing_waiting_says_so_and_starts_no_search(waiting) -> None:
    w = waiting
    w.client.post("/runs/1/reject", json={"company_ids": [1, 2, 3]})
    said = say(w, "approve")
    assert said["text"].startswith("Nothing is waiting for approval") and w.started == [] and sent(w) == []


# ---- "With Contact" is a filter, not part of the place ------------------------------------------------------------------


def test_with_contact_typed_as_the_place_is_a_filter_and_not_part_of_the_title(bot) -> None:
    bot.world.offer(*orgs("hospital", 2))
    made = bot.client.post("/runs", json={"what": "hospitals", "city": "Tamilnadu With Contact", "limit": 100})
    assert made.status_code == 202
    query = made.json()["query"]
    assert query["city"] == "Tamilnadu" and query["require"] == ["contact"]
    snap = bot.snap(made.json()["id"])
    assert snap["query"]["title"] == "Hospitals in Tamilnadu" and snap["query"]["require"] == ["contact"]


def test_the_chat_reads_the_same_filter_from_the_message(bot) -> None:
    bot.world.offer(*orgs("hospital", 2))
    bot.say("Hospitals in Tamilnadu With Contact")
    _, city, brief = bot.world.started[-1]
    assert city == "Tamilnadu" and brief.what == "hospitals" and brief.require == ["contact"]


# ---- the batch buttons -------------------------------------------------------------------------------------------------


def test_a_batch_with_no_verified_rows_cannot_be_approved_and_says_why(small_batches) -> None:
    bot = small_batches
    quiet = [org(f"{n.lower()}.in", f"Quiet {n} Hospital", "We are a hospital.", body=FILLER.replace(" Call +91 44 2345 6789.", ""))
             for n in ("Alpha", "Beta")]
    good = orgs("hospital", 2)
    bot.world.offer(*good, *quiet)
    bot.say("find 4 hospitals in Chennai")
    batches = {b["number"]: b for b in bot.snap(1)["batches"]}
    assert (batches[1]["verified"], batches[1]["can_approve"], batches[1]["why_not"]) == (2, True, None)
    assert (batches[2]["verified"], batches[2]["ready"], batches[2]["can_approve"]) == (0, 0, False)
    assert batches[2]["why_not"] == "0 verified rows in this batch"
    refused = bot.client.post("/runs/1/approve", json={"batch": 2})
    assert refused.status_code == 409 and "0 verified rows in batch 2" in refused.json()["detail"] and bot.sent() == []
    assert bot.client.post("/runs/1/approve", json={"batch": 1}).status_code == 200 and len(bot.sent()) == 2


# ---- the contact table, with the model down -----------------------------------------------------------------------------


def test_the_contact_table_is_written_from_stored_values_and_needs_no_model(bot) -> None:
    searched(bot, sites=orgs("hospital", 3))
    modelstate.record(modelerr.ModelFailure(modelerr.BAD_KEY, "the API key is invalid"))  # basic mode
    assert modelstate.unavailable() is not None
    before = len(bot.model.requests)
    said = bot.say("i need the original email or whatsapp numbers")
    assert len(bot.model.requests) == before  # no model call
    table = said.payload["contacts"]
    assert [r["name"] for r in table["rows"]] == ["H0 Hospital", "H1 Hospital", "H2 Hospital"]
    with Session(bot.engine) as s:  # every value is the stored one, with the page it was read from
        for row in table["rows"]:
            fields = s.get(m.CompanyFound, [c for c in bot.snap(1)["rows"] if c["name"] == row["name"]][0]["id"]).extra["fields"]
            assert row["phone"] == fields["phone"]["value"] and row["phone_source"] == fields["phone"]["source_url"]
            assert row["email"] is None and row["status"] == "Verified"
    assert table["ready"] == 3 and table["csv"] == "/runs/1/contacts.csv" and table["csv_label"] == "Download CSV with evidence"
    assert [b["label"] for b in said.payload["suggestions"]] == ["Approve all 3", "Not now"]
    assert "UNVERIFIED" in said.text and "@" not in said.text and "+91" not in said.text  # values are in the table, not typed
    assert bot.sent() == []  # showing contacts sends nothing


def test_the_contact_table_lists_only_verified_rows(bot) -> None:
    quiet = org("quiet.in", "Quiet Hospital", "We are a hospital.", body=FILLER.replace(" Call +91 44 2345 6789.", ""))
    searched(bot, sites=[*orgs("hospital", 2), quiet])
    said = bot.say("give me the phone numbers")
    assert [r["name"] for r in said.payload["contacts"]["rows"]] == ["H0 Hospital", "H1 Hospital"]


def test_the_contact_table_with_no_verified_row_says_so(bot) -> None:
    quiet = org("quiet.in", "Quiet Hospital", "We are a hospital.", body=FILLER.replace(" Call +91 44 2345 6789.", ""))
    searched(bot, sites=[quiet])
    said = bot.say("show me the emails")
    assert "no contacts to show" in said.text and "contacts" not in said.payload


def test_the_page_is_told_when_the_model_key_is_invalid_and_that_approval_still_works(bot) -> None:
    assert bot.client.get("/settings").json()["basic_mode"] is None
    modelstate.record(modelerr.ModelFailure(modelerr.BAD_KEY, "the API key is invalid"))
    banner = bot.client.get("/settings").json()["basic_mode"]
    assert banner["message"] == "The model key is invalid. Running in basic mode."
    assert "Approval still works" in banner["still_works"] and "free-form questions" in banner["needs_model"]
    modelstate.clear()  # Test connection succeeded
    assert bot.client.get("/settings").json()["basic_mode"] is None


def test_a_search_in_basic_mode_still_gets_verified_rows_that_can_be_approved(bot) -> None:
    modelstate.record(modelerr.ModelFailure(modelerr.BAD_KEY, "the API key is invalid"))
    searched(bot, sites=orgs("hospital", 3))
    rows = bot.snap(1)["rows"]
    assert len(rows) == 3 and all(r["approvable"] and r["checked_by"] == "code" for r in rows)
    assert bot.client.post("/runs/1/approve", json={}, headers=ASHA).status_code == 200 and len(bot.sent()) == 3


# ---- the CSV -----------------------------------------------------------------------------------------------------------


def test_the_csv_has_the_evidence_and_is_for_the_signed_in_admin_only(bot) -> None:
    searched(bot, sites=stamped(*orgs("hospital", 2)))
    assert bot.client.get("/runs/1/contacts.csv").status_code == 403  # not through the gateway: no login
    done = bot.client.get("/runs/1/contacts.csv", headers=ASHA)
    assert done.status_code == 200 and done.headers["content-type"].startswith("text/csv")
    assert "attachment" in done.headers["content-disposition"] and done.headers["cache-control"] == "no-store"
    rows = list(csv.DictReader(io.StringIO(done.text)))
    assert [r["organisation"] for r in rows] == ["H0 Hospital", "H1 Hospital"]
    assert rows[0]["phone"].startswith("+91") and rows[0]["phone_source_url"].startswith("https://h0hospital.in")
    assert "Call +91" in rows[0]["phone_evidence"] and rows[0]["phone_fetched_at"] == FETCHED  # the words and the time it was read
    assert rows[0]["status"] == "Verified"
    assert rows[0]["checked_by"] == "code" and rows[0]["run_id"] == "1"
    logged = [a for a in audit(bot, "contacts.exported")]
    assert len(logged) == 1 and logged[0].actor == "asha@example.com" and logged[0].detail["rows"] == 2
    assert "+91" not in json.dumps(logged[0].detail)  # the audit log keeps the count, never the contacts
    assert bot.client.get("/runs/404/contacts.csv", headers=ASHA).status_code == 404


@pytest.mark.parametrize("value,safe", [
    ("=HYPERLINK(\"http://x\")", True), ("@SUM(A1)", True), ("+cmd|' /C calc'!A0", True), ("-2+3", True),
    ("+91 44 2345 6789", False), ("info@example.in", False), ("Kaveri Hospital", False), ("+49 (30) 2345-6780", False),
])
def test_a_cell_a_spreadsheet_would_run_is_made_harmless_and_a_phone_number_is_left_alone(value, safe) -> None:
    out = contact_table._safe(value)
    assert out.startswith("'") is safe and out.lstrip("'") == value


# ---- keys ------------------------------------------------------------------------------------------------------------


def test_no_response_page_or_log_holds_the_key(bot, caplog) -> None:
    from test_real_flow import KEY

    searched(bot, sites=orgs("hospital", 2))
    seen = [bot.say("i need the original email or whatsapp numbers").text, bot.say("approve all").text]
    seen += [bot.client.get(p, headers=ASHA).text for p in ("/runs/1/gate", "/runs/1/contacts.csv", "/settings", "/agent/settings")]
    with Session(bot.engine) as s:
        seen.append(json.dumps([(a.action, a.detail) for a in s.scalars(select(kit.m.AuditLog))], default=str))
    seen.append(caplog.text)
    assert all(KEY not in text for text in seen)


def test_the_place_caution_names_the_place_without_the_filter_words() -> None:
    """A run saved with "Tamilnadu With Contact" as its place still says only the place in the note."""
    from app.services import confidence

    evidence = {"searched_city": "Tamilnadu With Contact", "fields": {"location": {"status": "not_found"}}}
    assert confidence.caution(evidence) == "Its website does not show Tamilnadu."
    assert confidence.caution({"searched_city": "Porto", "fields": {"location": {"status": "verified"}}}) is None
