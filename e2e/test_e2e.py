"""End-to-end suite against `docker compose` (mock leads, no vendor calls, nothing is sent to anyone).

Needs the stack up: docker compose -f infra/docker-compose.yml --env-file infra/.env up -d --wait
Test names carry their IDs: test_<ID>_...
"""

import re
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "infra/docker-compose.yml"), "--env-file", str(ROOT / "infra/.env")]
AGENTS = ["research", "ad", "outreach", "whatsapp", "calling", "qualifier", "handoff", "nurture", "closing", "analytics"]


def _env() -> dict[str, str]:
    return dict(
        l.strip().split("=", 1) for l in (ROOT / "infra/.env").read_text().splitlines() if "=" in l and not l.startswith("#")
    )


@pytest.fixture(scope="module")
def api() -> httpx.Client:
    env = _env()
    c = httpx.Client(base_url="http://localhost:8000", timeout=60)
    try:
        r = c.post("/auth/login", json={"email": env["ADMIN_EMAIL"], "password": env["ADMIN_PASSWORD"]})
    except httpx.HTTPError:
        pytest.skip("the stack is not running")
    c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
    return c


def lead() -> str:
    return f"e2e-{uuid.uuid4().hex[:10]}"


def send(api: httpx.Client, frm: str, to: str, lead_id: str, **body) -> dict:
    sid = api.post(f"/api/{frm}/chat/sessions", json={"title": "e2e", "lead_id": lead_id}).json()["id"]
    r = api.post(f"/api/{frm}/chat/sessions/{sid}/handoff", json={"to": to, "reason": "Chennai forwarder, e2e", **body})
    assert r.status_code == 200, r.text
    return r.json()


def arrived(api: httpx.Client, agent: str, lead_id: str, wait: float = 20) -> dict | None:
    end = time.time() + wait
    while time.time() < end:
        for item in api.get(f"/api/{agent}/inbox").json()["items"]:
            if item["lead_id"] == lead_id:
                return item
        time.sleep(0.5)
    return None


# (id, from, to, extra body). Numbers follow the flow image: 1 Research ... 9 Closing.
EDGES = [
    ("1to3", "research", "outreach", {}),
    ("3to4", "outreach", "whatsapp", {}),
    ("2to4", "ad", "whatsapp", {"approve": True}),
    ("4to5", "whatsapp", "calling", {}),
    ("5to6", "calling", "qualifier", {}),
    ("6to7", "qualifier", "handoff", {"payload": {"score": 82}}),
    ("6to8", "qualifier", "nurture", {"payload": {"score": 55}}),
    ("8to6", "nurture", "qualifier", {}),
]


@pytest.mark.parametrize(("edge", "frm", "to", "extra"), EDGES, ids=[e[0] for e in EDGES])
def test_F2_each_connection_works_end_to_end(api, edge, frm, to, extra) -> None:
    lead_id = lead()
    extra = dict(extra)
    approve = extra.pop("approve", False)
    made = send(api, frm, to, lead_id, **extra)
    if approve:
        assert made["status"] == "pending_approval"
        assert api.post(f"/api/{frm}/agent/handoffs/{made['id']}/approve").status_code == 200
    item = arrived(api, to, lead_id)
    assert item is not None, f"{frm} to {to} never reached the inbox"
    assert item["from"] == frm


@pytest.mark.parametrize(("frm",), [("handoff",), ("closing",)])
def test_F2_the_last_steps_reach_the_salesperson(api, frm) -> None:
    made = send(api, frm, "salesperson", lead())
    if made["status"] == "pending_approval":
        made = api.post(f"/api/{frm}/agent/handoffs/{made['id']}/approve").json()
    assert made["status"] in ("sent", "delivered")


def test_F5_a_pass_is_saved_in_both_logs_with_one_correlation_id(api) -> None:
    lead_id = lead()
    made = send(api, "research", "outreach", lead_id)
    inbox = arrived(api, "outreach", lead_id)
    assert inbox and inbox["correlation_id"] == made["correlation_id"] and made["correlation_id"]
    out = next(o for o in api.get("/api/research/outbox").json() if o["lead_id"] == lead_id)
    assert (out["from"], out["to"], out["reason"]) == ("research", "outreach", "Chennai forwarder, e2e")


def test_F3_a_route_not_in_the_flow_is_rejected_by_the_gateway(api) -> None:
    sid = api.post("/api/research/chat/sessions", json={"title": "e2e", "lead_id": lead()}).json()["id"]
    r = api.post(f"/api/research/chat/sessions/{sid}/handoff", json={"to": "closing", "reason": "x"})
    assert r.status_code in (400, 403, 409, 422) and "closing" in r.text


def test_F7_F8_a_stopped_agent_keeps_the_lead_waiting_and_the_others_keep_running(api) -> None:
    lead_id = lead()
    subprocess.run([*COMPOSE, "stop", "outreach-agent"], check=True, capture_output=True)
    try:
        made = send(api, "research", "outreach", lead_id)  # F7: the sender is not blocked
        assert made["status"] in ("sent", "pending_delivery")
        health = {a: api.get(f"/api/{a}/health").status_code for a in AGENTS if a != "outreach"}  # F8
        assert all(code == 200 for code in health.values()), health
        assert api.get("/api/outreach/health").status_code >= 500
    finally:
        subprocess.run([*COMPOSE, "start", "outreach-agent"], check=True, capture_output=True)
    for _ in range(60):
        if api.get("/api/outreach/health").status_code == 200:
            break
        time.sleep(1)
    assert arrived(api, "outreach", lead_id, wait=45), "the waiting lead was not delivered after restart"  # F7


@pytest.mark.parametrize("agent", AGENTS)
def test_CB1_each_agent_has_a_chat_session_api(api, agent) -> None:
    sid = api.post(f"/api/{agent}/chat/sessions", json={"title": "e2e", "lead_id": lead()})
    assert sid.status_code in (200, 201)
    assert api.get(f"/api/{agent}/chat/sessions/{sid.json()['id']}").status_code == 200


def test_CB4_a_session_of_one_agent_is_not_visible_to_another(api) -> None:
    sid = api.post("/api/research/chat/sessions", json={"title": "e2e", "lead_id": lead()}).json()["id"]
    assert api.get(f"/api/closing/chat/sessions/{sid}").status_code == 404


@pytest.mark.parametrize("agent", AGENTS)
def test_K2_the_settings_show_only_the_last_four_characters(api, agent) -> None:
    text = api.get(f"/api/{agent}/agent/settings").text
    assert not re.search(r"sk-[A-Za-z0-9_-]{8,}", text) and "last4" in text


def test_K5_one_agents_key_cannot_be_read_from_another_service(api) -> None:
    for agent in AGENTS:
        blob = api.get(f"/api/{agent}/agent/settings").text + api.get(f"/api/{agent}/agent/audit").text
        assert not re.search(r"sk-[A-Za-z0-9_-]{8,}", blob)
    db = subprocess.run(
        [*COMPOSE, "exec", "-T", "mysql", "mysql", "-N", "-ucf_closing", f"-p{_env()['CF_CLOSING_DB_PASSWORD']}",
         "-e", "SELECT COUNT(*) FROM cargoflow_research.agent_secrets"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert db.returncode != 0 and "denied" in db.stderr.lower()


def test_K1_the_stored_key_is_ciphertext_not_the_key(api) -> None:
    out = subprocess.run(
        [*COMPOSE, "exec", "-T", "mysql", "mysql", "-N", "-ucf_closing", f"-p{_env()['CF_CLOSING_DB_PASSWORD']}",
         "-e", "SELECT ciphertext FROM cargoflow_closing.agent_secrets LIMIT 1"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert out.returncode == 0 and out.stdout.strip(), out.stderr
    assert not out.stdout.strip().startswith("sk-") and "sk-proj" not in out.stdout
