"""Sends made-up leads through the running agent and checks every intake rule.

  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.intake_check
  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.intake_check --clear

Mock provider only, so nothing reaches WhatsApp. With an AI key saved, the replies use the model.
The leads stay afterwards so they can be seen on the dashboard; running it again replaces them.
"""
import os
import sys
import time
import uuid

import httpx

from cargoflow_shared.db import make_engine

from app.services import conversations

AGENT = "http://127.0.0.1:8004"
AD = "/api/v1/leads/from-ad-agent"
OUTREACH = "/api/v1/leads/from-outreach-agent"
PHONES = [f"9190000770{i:02d}" for i in range(1, 7)]
RUN = uuid.uuid4().hex[:6]  # so a run finds its own entries in the other agents' inboxes

failures: list[str] = []


def check(what: str, ok: bool, got: object = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {what}" + ("" if ok else f"   got: {got}"))
    if not ok:
        failures.append(what)


def ad(number: int, name: str, **more) -> dict:
    return {"lead_id": f"SMP-AD-{number}-{RUN}", "customer_name": name, "phone": PHONES[number - 1],
            "campaign_name": "Gulf Shipping Offer", "campaign_id": "CMP-SMP-1", "source": "ad_agent",
            "customer_context": "Clicked the Gulf shipping advertisement", "consent": True, **more}


def outreach(number: int, name: str, **more) -> dict:
    return {"lead_id": f"SMP-OUT-{number}-{RUN}", "prospect_name": name, "phone": PHONES[number - 1],
            "campaign_name": "Exporter Outreach", "source": "outreach_agent",
            "prospect_context": "Replied to an introduction email", "consent": True, **more}


def run(client: httpx.Client) -> None:
    ad_key = {"X-Agent-Key": os.environ["AD_AGENT_API_KEY"]}
    out_key = {"X-Agent-Key": os.environ["OUTREACH_AGENT_API_KEY"]}
    ids: dict[int, dict] = {}

    def send(path: str, key: dict, body: dict) -> httpx.Response:
        return client.post(path, json=body, headers=key)

    def chat(number: int) -> dict:
        return client.get(f"/conversations/{ids[number]['conversation_id']}").json()

    def record(number: int) -> dict:
        return client.get(f"/lead-inputs/{ids[number]['lead_record_id']}").json()

    def reply(number: int, text: str) -> dict:
        data = client.post("/webhook/mock", json={"phone": PHONES[number - 1], "text": text}).json()
        print(f"        lead : {text}\n        agent: {data['messages'][-1]['text'][:110]}")
        return data

    print("1. Ad Agent lead with consent")
    r = send(AD, ad_key, ad(1, "Ravi Sample", email="ravi@example.test", ad_platform="Instagram",
                            ad_name="Ship to Dubai", product_interest="Sea freight", location="Chennai",
                            budget="2 lakh", favourite_port="Chennai"))
    check("accepted as new (201)", r.status_code == 201, r.text)
    ids[1] = r.json()
    check("introduction queued", ids[1]["intro_queued"], ids[1])
    check("introduction mentions the product", "Sea freight" in chat(1)["messages"][0]["text"])
    check("unknown field kept", record(1)["extra"].get("favourite_port") == "Chennai", record(1)["extra"])

    print("2. Outreach Agent lead in Tamil")
    r = send(OUTREACH, out_key, outreach(2, "செல்வி", preferred_language="ta", language="ta",
                                         company="Sample Exports", designation="Owner",
                                         product_interest="Air freight"))
    check("accepted as new (201)", r.status_code == 201, r.text)
    ids[2] = r.json()
    check("introduction is in Tamil", "வணக்கம்" in chat(2)["messages"][0]["text"])
    check("company stored", record(2)["details"]["outreach"]["company"] == "Sample Exports")

    print("3. The same phone from the other agent")
    before = len(chat(1)["messages"])
    r = send(OUTREACH, out_key, outreach(1, "R. Sample", company="Ravi Traders", budget="9 lakh",
                                         timeline="Next month"))
    check("treated as duplicate (200)", r.status_code == 200 and r.json()["duplicate"], r.text)
    one = record(1)
    check("one record, both sources", one["sources"] == ["ad_agent", "outreach_agent"], one["sources"])
    check("original source kept", one["original_source"] == "ad_agent", one["original_source"])
    check("known budget not overwritten", one["budget"] == "2 lakh", one["budget"])
    check("missing timeline filled", one["timeline"] == "Next month", one["timeline"])
    check("both campaigns in history", len(one["history"]) == 2, len(one["history"]))
    check("no second introduction", len(chat(1)["messages"]) == before)

    print("4. No consent")
    r = send(AD, ad_key, ad(3, "Nila Sample", consent=False))
    ids[3] = r.json()
    check("stored", r.status_code == 201, r.text)
    check("no message sent", chat(3)["messages"] == [], chat(3)["messages"])

    print("5. Bad requests")
    check("wrong key refused (401)", send(AD, {"X-Agent-Key": "wrong"}, ad(6, "X")).status_code == 401)
    check("outreach key cannot post as ad (401)", send(AD, out_key, ad(6, "X")).status_code == 401)
    check("missing campaign_id refused (422)", send(AD, ad_key, ad(6, "X", campaign_id="")).status_code == 422)
    bad_source = send(AD, ad_key, ad(6, "X", source="outreach_agent"))
    check("wrong source refused (422)", bad_source.status_code == 422)
    listed = {row["phone"] for row in client.get("/lead-inputs").json()}
    check("nothing stored from them", PHONES[5] not in listed)

    print("6. Replies")
    check("price question goes to a person", reply(1, "What is the price?")["state"] == "handed_off")
    ids[4] = send(AD, ad_key, ad(4, "Kumar Sample")).json()
    answered = reply(4, "I want to ship garments from Tiruppur to Dubai next week")
    check("details picked up from the reply", bool(answered["answers"]), answered["answers"])
    check("call request recorded", reply(4, "Yes, please call me")["state"] == "call_requested")
    ids[5] = send(OUTREACH, out_key, outreach(5, "Meena Sample")).json()
    check("STOP opts out", reply(5, "STOP")["state"] == "opted_out")

    print("7. Other agents receive the requests")
    for agent, port, wanted in (("Handoff", 8007, f"SMP-AD-1-{RUN}"), ("Calling", 8005, f"SMP-AD-4-{RUN}")):
        service = f"http://{agent.lower()}-agent:{port}/inbox"
        found = False
        for _ in range(20):
            found = any(i["lead_id"] == wanted for i in httpx.get(service, timeout=5).json()["items"])
            if found:
                break
            time.sleep(1)
        check(f"{agent} Agent inbox has the lead", found, "not there after 20 seconds")


def main() -> None:
    engine = make_engine()
    removed = sum(conversations.delete_person(engine, phone) for phone in PHONES)
    if "--clear" in sys.argv:
        print(f"Removed {removed} check leads.")
        return
    if (os.environ.get("WHATSAPP_PROVIDER") or "mock") != "mock":
        sys.exit("This check runs on the mock provider only.")
    with httpx.Client(base_url=AGENT, timeout=90) as client:
        run(client)
    print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} CHECK(S) FAILED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
