"""Leads reach the Outreach Agent from the Research Agent and from nowhere else.

No endpoint, chat tool, screen or script can create a lead; the only inbound edge in the agent flow is Research; the
service refuses to start with a lead that has no Research origin; nothing is marked sent without a real provider; and
"collect the data from research" answers from the real records."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from app import models as m
from app.main import app
from app.services import origin, pipeline, sending
from app.services.chat_tools import TOOLS
from conftest import add_prospect, research_event, seed_leads, sending_on
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[3]
APP = REPO / "services" / "outreach-agent" / "app"
CONFIRM = {"confirm": True}


def lead_count(client: TestClient) -> int:
    return len(client.get("/leads").json())


# ---- there is one way in ---------------------------------------------------------------------------------------


def test_a_prospect_is_only_ever_built_in_the_intake_function() -> None:
    builders = []
    for f in APP.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if re.search(r"\bProspect\(", text.replace("class Prospect(", "")) and f.name != "__init__.py":
            builders.append(f.relative_to(APP).as_posix())
    assert builders == ["services/intake.py"]


def test_only_the_research_hand_off_calls_intake() -> None:
    callers = sorted(f.relative_to(APP).as_posix() for f in APP.rglob("*.py")
                     if re.search(r"\bintake\.receive\(", f.read_text(encoding="utf-8")))
    assert callers == ["services/runner.py"]
    runner = (APP / "services" / "runner.py").read_text(encoding="utf-8")
    assert len(re.findall(r"\.receive\(", runner)) == 3  # on_pass retries (2) and the final try; nothing else calls it


def test_no_endpoint_can_create_a_lead(client: TestClient) -> None:
    creators = [(sorted(r.methods - {"HEAD", "OPTIONS"}), r.path) for r in app.routes
                if getattr(r, "methods", None) and r.methods & {"POST", "PUT", "PATCH"}
                and re.search(r"lead|prospect|import|upload|csv|intake|research", r.path) and "{" not in r.path]
    assert creators == []  # every write on a lead needs an existing lead id
    for path in ("/leads", "/leads/import", "/leads/upload-csv", "/leads/add", "/leads/manual", "/leads/create",
                 "/prospects", "/prospects/intake", "/import", "/upload", "/sample-data", "/seed", "/demo",
                 "/research/import", "/leads/research"):
        for send in (client.post, client.put):
            assert send(path, json={**CONFIRM, "csv": "organisation,email\nX,x@x.in", "organisation": "X"}).status_code in (404, 405), path
    assert lead_count(client) == 0


def test_no_chat_tool_can_create_a_lead() -> None:
    assert not [name for name in TOOLS if re.search(r"import|upload|csv|add_lead|create_lead|new_lead", name)]


def test_the_agent_flow_has_one_inbound_edge_to_outreach_and_it_is_research() -> None:
    flow = json.loads((REPO / "shared" / "flow" / "agent_flow.json").read_text(encoding="utf-8"))
    inbound = [(e["from"], e["to"], e.get("kind", "normal")) for e in flow["edges"] if e["to"] == "outreach"]
    assert inbound == [("research", "outreach", "normal")]


def test_the_frontend_has_no_import_screen_for_outreach() -> None:
    src = REPO / "frontend" / "src" / "outreach"
    texts = {f.name: f.read_text(encoding="utf-8") for f in src.rglob("*.ts*")}
    offenders = [name for name, t in texts.items()
                 if re.search(r"upload-csv|leads/import|type=.file.|Import from Research|Upload CSV|Import leads", t, re.I)]
    assert offenders == []


# ---- the startup check -------------------------------------------------------------------------------------------


def test_the_service_does_not_start_while_a_lead_has_no_research_origin(client: TestClient, session: Session,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    session.add(m.Prospect(company_name="Typed By Hand Pvt Ltd", email="hand@typed.example", lead_source="manual",
                           raw_research={}))
    session.commit()
    with pytest.raises(origin.ForeignLeads), TestClient(app):
        pass
    monkeypatch.setenv("OUTREACH_ENFORCE_ORIGIN", "false")  # only to run the cleanup against such a database
    with TestClient(app) as started:
        assert started.get("/health").status_code == 200


def test_the_service_starts_when_every_lead_came_from_research(client: TestClient, session: Session) -> None:
    add_prospect(session)
    with TestClient(app) as started:
        assert started.get("/health").status_code == 200


# ---- nothing is marked sent without a provider ----------------------------------------------------------------


def approved_school_email(client: TestClient, session: Session) -> m.Email:
    """A School lead, drafted and its batch approved by a person: ready for the paced sender."""
    [lead] = seed_leads(client, dict(company_name="Sunrise School", email="head@sunriseschool.co.in", sector="School"))
    assert client.post(f"/leads/{lead}/draft", json=CONFIRM).status_code == 200
    assert client.post("/batches/School/approve", json=CONFIRM).json()["approved"]
    session.expire_all()
    return session.scalars(select(m.Email)).one()


def test_with_no_provider_nothing_is_sent_or_marked_sent(client: TestClient, engine: Engine, session: Session) -> None:
    email = approved_school_email(client, session)
    assert email.status == "approved"
    runner = client.app.state.runner  # type: ignore[attr-defined]
    assert sending.send_due(engine, runner.settings, runner.mailer) == 0
    queue = client.get("/send-queue").json()
    assert queue["settings"]["mode"] == "off" and "sending is off" in queue["settings"]["state"]
    session.expire_all()
    stored = session.get_one(m.Email, email.id)
    assert stored.sent_at is None and stored.smtp_message_id is None and stored.status == "approved"
    assert session.scalar(select(func.count()).select_from(m.EmailEvent).where(m.EmailEvent.type != "drafted")) == 0
    assert pipeline.SENT_EVENTS == ("smtp_accepted",)  # the only thing that counts as sent


def test_a_send_is_counted_only_after_the_provider_accepts_it(client: TestClient, engine: Engine, session: Session) -> None:
    email = approved_school_email(client, session)
    mailer = sending_on(client)
    runner = client.app.state.runner  # type: ignore[attr-defined]
    assert sending.send_due(engine, runner.settings, mailer) == 1 and len(mailer.sent) == 1
    session.expire_all()
    stored = session.get_one(m.Email, email.id)
    assert stored.status == "smtp_accepted" and stored.smtp_message_id and stored.sent_at is not None


# ---- "collect the data from research" answers from the real records -------------------------------------------


def test_collect_the_data_from_research_with_nothing_arrived(client: TestClient, chat: Any) -> None:
    reply = chat("collect the data from research")["reply"]
    assert reply["summary"].startswith("Nothing has arrived from the Research Agent yet")
    assert 2 <= len(reply["follow_ups"]) <= 4
    assert "Open the Research Agent" in reply["follow_ups"] and "Show events" in reply["follow_ups"]
    assert lead_count(client) == 0  # asking never creates anything


def test_collect_the_data_from_research_reports_the_real_leads_and_offers_the_next_step(client: TestClient, chat: Any) -> None:
    seed_leads(client, *[dict(company_name=f"Run 73 Hospital {i}", email=f"h{i}@hospital{i}.co.in", sector="Healthcare",
                              run_id=73) for i in range(3)])
    reply = chat("collect the data from research")["reply"]
    assert reply["summary"].startswith("3 leads arrived from Research run 73.") and "Draft emails?" in reply["summary"]
    assert 2 <= len(reply["follow_ups"]) <= 4 and "Draft emails" in reply["follow_ups"]
    facts = reply["cards"][0]["items"]
    assert {"Leads from Research": "3"} in facts or any("3" in str(v) for f in facts for v in f.values())
    assert lead_count(client) == 3


@pytest.mark.parametrize("text", ["colect the data from resarch", "get data from reserch", "check research",
                                  "did anything come from research", "Collect the data from the research agent"])
def test_typos_are_understood(chat: Any, text: str) -> None:
    assert chat(text)["reply"]["summary"].startswith("Nothing has arrived"), text


def test_nothing_in_the_chat_offers_to_import_or_add_a_lead(chat: Any) -> None:
    for text in ("import leads", "import leads from research", "add a lead called Acme", "upload a csv"):
        reply = chat(text)["reply"]
        labels = " ".join(reply["follow_ups"]).lower()
        assert "import" not in labels and "upload" not in labels and "csv" not in labels, text


def test_the_buttons_are_chosen_by_code_from_the_state(client: TestClient, chat: Any) -> None:
    seed_leads(client, dict(company_name="Harbour Hospital", email="a@harbourhospital.co.in", sector="Healthcare"))
    buttons = chat("what is new from research")["reply"]["follow_ups"]
    assert 2 <= len(buttons) <= 4 and "Draft emails" in buttons and len(set(buttons)) == len(buttons)


def test_open_the_research_agent_points_to_the_research_page(chat: Any) -> None:
    summary = chat("open the research agent")["reply"]["summary"]
    assert "/agents/research" in summary and "Nothing can be added by hand" in summary


def test_a_refused_hand_off_is_reported_in_the_chat_and_in_events(client: TestClient, chat: Any, runner: Any) -> None:
    import asyncio

    asyncio.run(runner.on_pass(research_event(5, run_id=None), None))
    summary = chat("collect the data from research")["reply"]["summary"]
    assert "1 hand-off(s) were refused" in summary
    events = chat("show events")["reply"]["summary"]
    assert "Lead refused" in events


def test_the_lead_page_says_where_the_lead_came_from(client: TestClient) -> None:
    (lead_id,) = seed_leads(client, dict(company_name="Run 73 Hospital", email="h@hospital.co.in", sector="Healthcare",
                                         run_id=73))
    detail = client.get(f"/leads/{lead_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["origin_line"] == "From Research run 73, approved by owner on 23 Dec"
    assert detail.json()["research_origin"]["run_id"] == 73
