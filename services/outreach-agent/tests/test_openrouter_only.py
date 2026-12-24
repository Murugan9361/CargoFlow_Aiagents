"""The Outreach Agent uses OpenRouter only, through the shared provider layer. Nothing about OpenAI is left in it.

Covers: the repo scan, the settings and the chat header, the key (write-only, encrypted, last 4, rotate, delete),
Test connection, plain model errors in the chat, and that a model failure never takes the page down or produces a
made-up answer. A fake provider and a fake transport stand in for OpenRouter: UNVERIFIED against the real service."""

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from cargoflow_shared.llm import errors, providers as p
from conftest import FakeModel, seed_leads
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[3]
SERVICE = REPO / "services" / "outreach-agent"
KEY = "sk-or-v1-" + "t" * 40
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".venv", "dist"}
NAMES = re.compile(r"openai|gpt-\d|chatgpt|api\.openai", re.IGNORECASE)


def files(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    return [f for f in root.rglob("*") if f.is_file() and f.suffix in suffixes and not (set(f.parts) & SKIP_DIRS)]


# ---- Part 1: nothing about OpenAI is left in the Outreach Agent ---------------------------------------------------


def test_no_openai_call_sdk_url_env_or_label_in_the_outreach_agent() -> None:
    found = []
    here = Path(__file__).resolve()
    paths = files(SERVICE, (".py", ".txt", ".md", ".ini", ".example", ".yml", ".json", ".mako", ".toml", ".cfg"))
    paths += [SERVICE / "Dockerfile", SERVICE / ".env.example"]
    paths += files(REPO / "frontend" / "src" / "outreach", (".ts", ".tsx", ".css", ".json"))
    paths += [f for f in files(REPO / "frontend" / "src" / "tests", (".tsx", ".ts")) if "Outreach" in f.name]
    for f in paths:
        if f.resolve() == here or not f.exists():
            continue
        for number, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            if NAMES.search(line):
                found.append(f"{f.relative_to(REPO)}:{number}: {line.strip()[:100]}")
    assert found == []


def test_the_outreach_service_block_in_compose_has_no_openai_setting() -> None:
    compose = (REPO / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    block = compose.split("\n  outreach-agent:\n", 1)[1].split("\n  whatsapp-agent:\n", 1)[0]
    assert "outreach-agent" in block or "cf_outreach" in block
    assert NAMES.search(block) is None and "OPENAI" not in block


def test_the_requirements_have_no_openai_sdk() -> None:
    assert NAMES.search((SERVICE / "requirements.txt").read_text(encoding="utf-8")) is None


def test_outreach_may_only_use_openrouter(client: TestClient, model: FakeModel) -> None:
    s = client.get("/agent/settings").json()
    assert s["provider"] == "openrouter" and list(s["providers"]) == ["openrouter"] and s["provider_label"] == "OpenRouter"
    assert client.put("/agent/settings", json={"provider": "openai"}).status_code in (400, 409, 422)
    assert client.put("/agent/settings", json={"provider": "anthropic"}).status_code in (400, 409, 422)
    assert client.get("/agent/settings").json()["provider"] == "openrouter"


def test_model_max_tokens_and_provider_are_shown_and_come_from_settings(client: TestClient, model: FakeModel) -> None:
    s = client.get("/agent/settings").json()
    assert s["max_tokens"] == 600 and s["model"]  # small by default: a short reply never needs more
    changed = client.put("/agent/settings", json={"model": "anthropic/claude-haiku-4.5", "max_tokens": 300}).json()
    assert (changed["model"], changed["max_tokens"], changed["provider"]) == ("anthropic/claude-haiku-4.5", 300, "openrouter")
    assert changed["llm_mode"] == "live" and changed["llm_mode_note"] == "using the agent key · OpenRouter"


def test_the_chat_header_names_the_key_and_the_provider(client: TestClient, model: FakeModel) -> None:
    assert client.get("/agent/settings").json()["llm_mode_note"] == "using the agent key · OpenRouter"


def test_the_real_provider_is_openrouter_with_the_settings_model(client: TestClient, engine: Engine) -> None:
    """Without the fake: the kit builds the shared OpenRouter provider and wraps it, with the model from settings."""
    from app.kit import _OutreachFirst
    from app.kit import kit as app_kit
    from cargoflow_shared.keystore import SecretBox
    from cryptography.fernet import Fernet

    app_kit.box = SecretBox(Fernet.generate_key().decode())
    assert client.put("/agent/secret", json={"api_key": KEY}).status_code == 200
    client.put("/agent/settings", json={"model": "anthropic/claude-sonnet-5.5"})
    with Session(engine) as s:
        provider = app_kit.make_provider(s)
    assert isinstance(provider, _OutreachFirst) and isinstance(provider.inner, p.OpenRouterProvider)
    assert provider.model == "anthropic/claude-sonnet-5.5" and provider.inner.base_url.startswith("https://")


# ---- the key: write-only, encrypted, last 4, rotate, delete ------------------------------------------------------


def test_the_key_is_write_only_encrypted_and_never_returned(client: TestClient, engine: Engine, model: FakeModel,
                                                            caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    status = client.get("/agent/secret")
    assert status.json()["agent"] == {"configured": True, "last4": "tttt", "provider": "openrouter",
                                      "rotated_at": status.json()["agent"]["rotated_at"]}
    surfaces = [client.get(path).text for path in ("/agent/secret", "/agent/settings", "/health", "/leads", "/send-queue")]
    surfaces.append(client.post("/agent/secret/test").text)
    for body in surfaces:
        assert KEY not in body and "sk-or-v1-tttt" not in body
    with engine.connect() as conn:
        stored = conn.execute(text("select ciphertext from agent_secrets")).scalar_one()
    assert KEY not in str(stored) and "sk-or" not in str(stored)  # encrypted at rest
    assert KEY not in caplog.text


def test_rotate_changes_the_last4_and_delete_removes_the_key(client: TestClient, model: FakeModel) -> None:
    rotated = client.post("/agent/secret/rotate", json={"api_key": "sk-or-v1-" + "a" * 36 + "wxyz"}).json()
    assert rotated["agent"]["last4"] == "wxyz" and rotated["agent"]["configured"]
    gone = client.delete("/agent/secret").json()
    assert gone["agent"]["configured"] is False and gone["agent"]["last4"] is None
    s = client.get("/agent/settings").json()
    assert s["llm_mode"] == "no_key" and s["llm_mode_note"].startswith("No API key is set for the Outreach Agent")


# ---- Test connection ---------------------------------------------------------------------------------------------


def test_test_connection_says_the_key_works(client: TestClient, model: FakeModel) -> None:
    body = client.post("/agent/secret/test").json()
    assert body["ok"] is True and body["mode"] == "live" and "accepted the key" in body["message"]


@pytest.mark.parametrize(
    ("failure", "kind", "words"),
    [
        (errors.ModelFailure(errors.BAD_KEY), "invalid_key", "The API key is invalid"),
        (errors.ModelFailure(errors.PAYMENT), "payment_required", "no credits or the request is too large"),
        (errors.ModelFailure(errors.RATE), "rate_limited", "rate limited"),
        (errors.ModelFailure(errors.DOWN), "unavailable", "The model service is down"),
    ],
)
def test_test_connection_reports_each_failure_in_plain_words(client: TestClient, model: FakeModel,
                                                             monkeypatch: pytest.MonkeyPatch, failure: Any, kind: str,
                                                             words: str) -> None:
    async def failing_ping() -> None:
        raise failure

    monkeypatch.setattr(model, "ping", failing_ping)
    body = client.post("/agent/secret/test").json()
    assert body["ok"] is False and body["kind"] == kind and words in body["message"]
    assert "HTTP" not in body["message"] and KEY not in json.dumps(body)


def test_test_connection_without_a_key_says_so_and_does_not_pretend(client: TestClient) -> None:
    r = client.post("/agent/secret/test")
    assert r.status_code == 409 and "No API key is set for the Outreach Agent" in r.json()["detail"]


# ---- the chat when the model fails ----------------------------------------------------------------------------


def events(body: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for block in body.split("\n\n"):
        name = next((x[7:] for x in block.splitlines() if x.startswith("event: ")), None)
        data = next((x[6:] for x in block.splitlines() if x.startswith("data: ")), None)
        if name and data:
            out[name] = json.loads(data)
    return out


@pytest.mark.parametrize(
    ("failure", "words"),
    [
        (errors.ModelFailure(errors.BAD_KEY), "The API key is invalid"),
        (errors.ModelFailure(errors.PAYMENT), "no credits or the request is too large"),
        (errors.ModelFailure(errors.RATE), "rate limited"),
        (errors.ModelFailure(errors.DOWN), "The model service is down"),
    ],
)
def test_a_model_failure_in_the_chat_says_what_failed_and_makes_nothing_up(
    client: TestClient, model: FakeModel, monkeypatch: pytest.MonkeyPatch, failure: Any, words: str
) -> None:
    seed_leads(client, dict(company_name="Harbour Test College", email="a@harbourtest.co.in", sector="College"))

    async def failing(**_: Any) -> Any:
        raise failure

    monkeypatch.setattr(model, "complete", failing)
    sid = client.post("/chat/sessions", json={"title": "t"}).json()["id"]
    body = events(client.post(f"/chat/sessions/{sid}/messages", json={"content": "how many leads"}).text)
    assert words in body["error"]["message"] and body["error"]["kind"] == failure.kind
    assert "HTTP" not in body["error"]["message"] and "result" not in body  # no fake fallback answer
    assert client.get("/leads").status_code == 200 and len(client.get("/leads").json()) == 1  # the page still loads
    assert not [m for m in client.get(f"/chat/sessions/{sid}").json()["messages"] if m["role"] == "assistant"]


async def test_a_429_is_retried_inside_the_provider_before_the_chat_sees_it() -> None:
    """The retry lives in the provider: a rate limit that clears is invisible to the person."""
    answers = [httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"code": 429, "message": "slow"}}),
               httpx.Response(200, json={"choices": [{"message": {"content": '{"summary": "ok"}'}}], "usage": {}})]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    from app.kit import OutreachReply

    provider = p.OpenRouterProvider("anthropic/claude-sonnet-5.5", KEY, sleep=sleep, attempts=3,
                                    client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: answers.pop(0))))
    done = await provider.complete(system="s", messages=[{"role": "user", "content": "q"}], schema=OutreachReply,
                                   max_tokens=100)
    assert done.parsed.summary == "ok" and waits == [1.0]
