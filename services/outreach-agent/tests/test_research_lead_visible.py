"""A lead the Research Agent sent after a person's click is visible in Outreach with its evidence and its approver.

Leads shows where each contact was read (source link, fetch time) and who approved it; the Sector Batches tab
holds the lead's draft under its sector. Nothing is sent: a draft still waits for its own approval (tests only).
"""

import time

from app.services.runner import Runner
from conftest import research_event
from fastapi.testclient import TestClient

SNIPPET = "Call us on +91 44 2345 6789 or write to office@lotushospital.example"
EVIDENCE = {"source_url": "https://lotushospital.example/contact", "fetched_at": "2026-12-23T05:00:00Z", "snippet": SNIPPET}


def hospital(n: int = 1, **body: object) -> dict:
    return research_event(
        n,
        organisation="Lotus Hospital",
        organisation_type="Hospital",
        city="Coimbatore",
        email="office@lotushospital.example",
        emails=[{"kind": "general", "value": "office@lotushospital.example", "evidence": EVIDENCE}],
        phones=[{"kind": "main", "value": "+91 44 2345 6789", "evidence": EVIDENCE}],
        sources=[{"url": EVIDENCE["source_url"], "fetched_at": EVIDENCE["fetched_at"]}],
        approved_by="priya@cargoflow.in",
        approved_at="2026-12-24T09:42:00",
        run_id=97,
        **body,
    )


async def test_the_lead_shows_its_evidence_and_who_approved_it(client: TestClient, runner: Runner) -> None:
    await runner.on_pass(hospital(), None)
    [lead] = client.get("/leads").json()
    research = lead["research"]
    assert lead["organisation"] == "Lotus Hospital" and lead["email"] == "office@lotushospital.example"
    assert research["source"] == "Research Agent" and research["run_id"] == 97
    assert research["approved_by"] == "priya@cargoflow.in"  # the person who clicked, not a default
    assert research["verified_email"] is True and research["genuine"] is True
    assert research["sources"] == [{"url": EVIDENCE["source_url"], "fetched_at": EVIDENCE["fetched_at"]}]
    assert "run 97" in research["from"] and "priya@cargoflow.in" in research["from"]
    detail = client.get(f"/leads/{lead['id']}").json()
    assert detail["origin_line"] == research["from"]
    assert detail["research_origin"]["evidence"]["emails"][0]["evidence"]["snippet"] == SNIPPET


async def test_the_lead_sits_in_its_sector_batch_and_nothing_is_sent(client: TestClient, runner: Runner) -> None:
    await runner.on_pass(hospital(), None)
    [lead] = client.get("/leads").json()
    assert lead["sector"] == "Other" and lead["approval_status"] == "approved"
    assert client.post("/drafts/generate", json={"confirm": True}).status_code == 202
    for _ in range(100):
        if client.get("/drafts/generate").json()["state"] == "done":
            break
        time.sleep(0.05)
    drafts = [d for d in client.get("/drafts").json() if d["lead_id"] == lead["id"]]
    assert len(drafts) == 1 and drafts[0]["email_status"] == "pending_approval"  # waiting for the draft approval
    assert drafts[0]["approved_by"] is None and drafts[0]["sent_at"] is None
