"""HTTP API of the one Outreach view: confirmation on every change, live data only, one stage tab per lead,
customer statuses Interested / Little ok / Not interested, and the old prospect view's endpoints gone."""

from app.config import Settings
from conftest import seed_leads, sending_on
from fastapi.testclient import TestClient

CONFIRM = {"confirm": True}
LEADS = [
    dict(company_name="Harbour Test College", contact_name="Meena Das", contact_role="Principal",
         email="meena@harbourtest.co.in", phone="+91 98400 11111", sector="College", location="Kochi",
         whatsapp_permission=True),
    dict(company_name="Lotus Test School", contact_name="Asha Verma", contact_role="Head of Admissions",
         email="asha@lotustest.co.in", phone=None, sector="School", location="Pune"),
    dict(company_name="Blue Test Infotech", contact_name="Ravi Kumar", contact_role="CTO",
         email="ravi@bluetest.co.in", phone=None, sector="IT", location="Chennai"),
]  # fmt: skip


def leads(client: TestClient) -> dict[str, dict]:
    return {r["organisation"]: r for r in client.get("/leads").json()}


def load(client: TestClient) -> dict[str, dict]:
    """Three leads, as approved Research hand-offs would have created them."""
    assert len(seed_leads(client, *LEADS)) == 3
    return leads(client)


def send_all(client: TestClient) -> None:
    """Draft, approve each sector batch, and let the paced sender send every approved email (recording mailer)."""
    mailer = sending_on(client)
    for row in leads(client).values():
        assert client.post(f"/leads/{row['id']}/draft", json=CONFIRM).status_code in (200, 409)  # 409: already drafted
    for sector in ("College", "School", "IT"):
        assert client.post(f"/batches/{sector}/approve", json=CONFIRM).json()["approved"]
    runner = client.app.state.runner  # type: ignore[attr-defined]
    from app.services import sending

    sending.send_due(runner.engine, runner.settings, mailer)
    assert len(mailer.sent) == 3


def test_every_change_needs_confirmation(client: TestClient) -> None:
    assert client.post("/send/pause", json={}).status_code == 422
    assert client.post("/suppression", json={"emails": ["a@b.example"]}).status_code == 422


def test_stages_follow_the_flow_and_never_overlap(client: TestClient) -> None:
    rows = load(client)
    assert {r["stage"] for r in rows.values()} == {"leads"} and {r["customer"] for r in rows.values()} == {None}
    send_all(client)
    rows = leads(client)
    assert {r["stage"] for r in rows.values()} == {"no-reply"}

    names = ("Harbour Test College", "Lotus Test School", "Blue Test Infotech")
    college, school, it = (rows[n]["id"] for n in names)
    client.post(f"/leads/{college}/replies", json={**CONFIRM, "text": "Interested. What is the price for 3 users?"})
    client.post(f"/leads/{school}/replies", json={**CONFIRM, "text": "Hmm, I have a question first."})
    client.post(f"/leads/{it}/replies", json={**CONFIRM, "text": "Not interested, thanks."})
    rows = leads(client)
    status = {n: (rows[n]["customer"], rows[n]["stage"]) for n in names}
    assert status == {
        "Harbour Test College": ("Interested", "handoff"),
        "Lotus Test School": ("Little ok", "whatsapp"),
        "Blue Test Infotech": ("Not interested", "viewed"),
    }
    assert rows["Blue Test Infotech"]["suppressed"]  # not interested is suppressed
    # Each lead is in exactly one stage tab, so the tab lists add up to the leads.
    assert [h["lead_id"] for h in client.get("/handoff").json()] == [college]
    assert [w["lead_id"] for w in client.get("/whatsapp").json()] == [school]
    assert [v["lead_id"] for v in client.get("/viewed").json()] == [it]
    wa = client.get("/whatsapp").json()[0]
    assert not wa["eligible"] and wa["message"] is None  # no number or consent: Email only


def test_upset_reply_stops_everything_and_hands_over(client: TestClient) -> None:
    rows = load(client)
    send_all(client)
    lead = rows["Harbour Test College"]["id"]
    r = client.post(f"/leads/{lead}/replies", json={**CONFIRM, "text": "Stop spamming me, this is ridiculous."})
    detail = r.json()
    assert detail["response_status"] == "upset" and detail["upset"] and detail["suppressed"]
    assert detail["stage"] == "handoff"
    assert {h["target"]: h["trigger"] for h in detail["handoffs"]}["handoff"] == "upset"
    assert client.get("/handoff").json()[0]["upset"] is True


def test_a_person_routes_a_lead_and_it_moves_tabs(client: TestClient) -> None:
    rows = load(client)
    college, school = rows["Harbour Test College"]["id"], rows["Lotus Test School"]["id"]
    r = client.post("/whatsapp", json={**CONFIRM, "lead_ids": [college, school], "actor": "priya@cargoflow.in"})
    assert r.json()["routed"] == [college] and r.json()["blocked"][0]["lead_id"] == school
    assert leads(client)["Harbour Test College"]["stage"] == "whatsapp"
    r = client.post("/handoff", json={**CONFIRM, "lead_ids": [college]})
    rows = leads(client)
    assert rows["Harbour Test College"]["stage"] == "handoff" and len(client.get("/whatsapp").json()) == 1


def test_lead_side_panel_has_details_timeline_and_notes(client: TestClient) -> None:
    lead = load(client)["Harbour Test College"]["id"]
    r = client.post(f"/leads/{lead}/notes", json={**CONFIRM, "text": "Call after 3 pm", "actor": "priya@cargoflow.in"})
    d = r.json()
    assert d["company_name"] == "Harbour Test College" and d["phone"] and d["stage"] == "leads"
    note = next(a for a in d["activities"] if a["action"] == "note.added")
    assert note["detail"]["text"] == "Call after 3 pm" and note["actor"] == "owner (priya@cargoflow.in)"
    d = client.put(f"/leads/{lead}/eligibility", json={**CONFIRM, "whatsapp_permission": False}).json()
    assert d["whatsapp_permission"] is False
    d = client.post(f"/leads/{lead}/suppress", json={**CONFIRM, "note": "asked by phone"}).json()
    assert d["suppressed"] and client.get(f"/leads/{lead}").json()["suppressed"]


def test_incomplete_record_can_be_corrected(client: TestClient) -> None:
    seed_leads(client, dict(company_name="No Mail Test College", email=None, phone="+91 98400 22222", sector="College"))
    lead = leads(client)["No Mail Test College"]
    assert lead["intake"] == "Invalid"
    d = client.post(f"/leads/{lead['id']}/fix", json={**CONFIRM, "email": "office@nomailtest.example"}).json()
    assert d["intake_status"] == "valid" and d["raw_research"]["email"] is None  # the source record is kept


def test_verified_events_cannot_be_faked(client: TestClient) -> None:
    rows = load(client)
    lead = rows["Lotus Test School"]["id"]
    assert client.post(f"/leads/{lead}/draft", json=CONFIRM).status_code == 200  # drafted, never sent: sending is off
    email_id = client.get(f"/leads/{lead}").json()["emails"][0]["id"]
    r = client.post(f"/emails/{email_id}/events", json={**CONFIRM, "type": "opened", "source": "dsn", "evidence": "x"})
    assert r.status_code == 422  # an open is never taken on trust
    event = {**CONFIRM, "type": "delivery_confirmed", "source": "dsn", "evidence": "2.0.0"}
    assert client.post(f"/emails/{email_id}/events", json=event).status_code == 409  # it was never sent
    # Once a server really accepted it, a delivery report from the mail system is taken.
    send_all(client)
    assert client.post(f"/emails/{email_id}/events", json=event).status_code == 200


def test_live_data_only_and_the_old_view_is_gone(client: TestClient) -> None:
    assert client.get("/leads").json() == [] and client.get("/drafts").json() == []
    for path in ("/prospects", "/summary", "/activity", "/sectors", "/batches", "/handoffs", "/emails", "/settings",
                 "/chat-actions", "/sample-data"):  # fmt: skip
        assert client.get(path).status_code in (404, 405), path
    assert client.post("/assistant/ask", json={"question": "hi"}).status_code == 404
    assert client.post("/prospects/intake", json={"prospects": []}).status_code == 404


def test_env_defaults_are_safe() -> None:
    s = Settings.from_env({})
    assert (s.real_sending_enabled, s.sends_for_real, s.followup_enabled, s.reengagement_enabled) == (
        False,
        False,
        False,
        False,
    )
    assert s.sending_mode == "off"
