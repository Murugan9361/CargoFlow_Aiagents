from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from app.config import PREFIXES, Settings
from app.main import create_app
from fastapi.testclient import TestClient

EMAIL, PASSWORD = "admin@example.test", "test-password-123"


class FakePipeline:
    def __init__(self, counts: dict[str, int]) -> None:
        self.counts, self.key = counts, ""

    async def __aenter__(self) -> "FakePipeline":
        return self

    async def __aexit__(self, *args: Any) -> None:
        pass

    def incr(self, key: str) -> None:
        self.key = key.rsplit(":", 1)[0]

    def expire(self, key: str, seconds: int) -> None:
        pass

    async def execute(self) -> list[Any]:
        self.counts[self.key] = self.counts.get(self.key, 0) + 1
        return [self.counts[self.key], True]


class FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self.counts)

    async def aclose(self) -> None:
        pass


def upstream(request: httpx.Request) -> httpx.Response:
    if request.url.host == "calling-agent":
        raise httpx.ConnectError("down", request=request)
    return httpx.Response(200, json={"host": request.url.host, "path": request.url.path})


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        jwt_secret="test-secret-that-is-at-least-32-bytes",
        admin_email=EMAIL,
        admin_password=PASSWORD,
        rate_limit_per_minute=1000,
        login_rate_limit_per_minute=3,
    )
    app = create_app(settings)
    app.state.redis = FakeRedis()
    with TestClient(app) as c:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        yield c


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    r = client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok", "service": "gateway"}


def test_wrong_password(client: TestClient) -> None:
    assert client.post("/auth/login", json={"email": EMAIL, "password": "nope"}).status_code == 401


@pytest.mark.parametrize("prefix", list(PREFIXES))
def test_prefix_needs_token(client: TestClient, prefix: str) -> None:
    assert client.get(f"/api/{prefix}/health").status_code == 401


@pytest.mark.parametrize("prefix", [p for p in PREFIXES if p != "calling"])
def test_prefix_reaches_its_service(client: TestClient, auth: dict[str, str], prefix: str) -> None:
    r = client.get(f"/api/{prefix}/health", headers=auth)
    assert r.json() == {"host": f"{prefix}-agent", "path": "/health"}


def test_down_service_returns_503(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/api/calling/health", headers=auth).status_code == 503


def test_aggregate_reports_the_down_service(client: TestClient, auth: dict[str, str]) -> None:
    rows = client.get("/api/agents/health", headers=auth).json()
    assert len(rows) == 10
    assert [r["service"] for r in rows if not r["healthy"]] == ["calling-agent"]


def test_login_rate_limit(client: TestClient) -> None:
    body = {"email": EMAIL, "password": "nope"}
    assert [client.post("/auth/login", json=body).status_code for _ in range(4)] == [401, 401, 401, 429]


def test_cors(client: TestClient) -> None:
    headers = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"}
    r = client.options("/api/agents/health", headers=headers)
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


# ---- agent flow, chat proxy and shared key -----------------------------------------------------------


def test_flow_endpoint_serves_the_shared_config(client: TestClient, auth: dict[str, str]) -> None:
    body = client.get("/api/flow", headers=auth).json()
    assert len(body["edges"]) == 14 and client.get("/api/flow").status_code == 401


def test_a_handoff_outside_the_flow_is_rejected_at_the_gateway(
    client: TestClient, auth: dict[str, str]
) -> None:
    r = client.post(
        "/api/research/chat/sessions/abc/handoff", headers=auth, json={"to": "whatsapp", "reason": "x"}
    )
    assert r.status_code == 422
    assert r.json()["code"] == "route_not_allowed" and r.json()["allowed"] == ["outreach"]


def test_an_escalation_without_a_trigger_is_rejected_at_the_gateway(
    client: TestClient, auth: dict[str, str]
) -> None:
    r = client.post(
        "/api/whatsapp/chat/sessions/abc/handoff", headers=auth, json={"to": "handoff", "reason": "x"}
    )
    assert r.status_code == 422 and "only for" in r.json()["detail"]


def test_an_allowed_handoff_is_forwarded(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post(
        "/api/research/chat/sessions/abc/handoff", headers=auth, json={"to": "outreach", "reason": "x"}
    )
    assert r.status_code == 200 and r.json()["path"] == "/chat/sessions/abc/handoff"
    r = client.post(
        "/api/qualifier/chat/sessions/abc/handoff", headers=auth, json={"to": "nurture", "reason": "x"}
    )
    assert r.status_code == 200  # the score rule is checked by the agent, which has the score


def test_chat_stream_passes_through(auth: dict[str, str]) -> None:
    def sse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"event: started\ndata: {}\n\nevent: done\ndata: {}\n\n",
        )

    settings = Settings(
        jwt_secret="test-secret-that-is-at-least-32-bytes",
        admin_email=EMAIL,
        admin_password=PASSWORD,
        rate_limit_per_minute=1000,
    )
    app = create_app(settings)
    app.state.redis = FakeRedis()
    with TestClient(app) as c:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(sse))
        token = c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
        r = c.post(
            "/api/qualifier/chat/sessions/abc/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={"content": "hi"},
        )
    assert r.headers["content-type"].startswith("text/event-stream") and r.text.count("event:") == 2


def test_shared_key_goes_to_every_agent_and_is_never_returned(auth: dict[str, str]) -> None:
    seen: list[tuple[str, str, bytes]] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path, request.content))
        return httpx.Response(200, json={"agent": {"configured": False}})

    settings = Settings(
        jwt_secret="test-secret-that-is-at-least-32-bytes",
        admin_email=EMAIL,
        admin_password=PASSWORD,
        rate_limit_per_minute=1000,
    )
    app = create_app(settings)
    app.state.redis = FakeRedis()
    key = "sk-shared-test-key-1234567890"
    with TestClient(app) as c:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(record))
        token = c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
        head = {"Authorization": f"Bearer {token}"}
        r = c.put("/api/shared-key", headers=head, json={"api_key": key})
        bad = c.put("/api/shared-key", headers=head, json={"api_key": "zq9x-bad"})
    assert r.status_code == 200 and set(r.json()) == set(PREFIXES) and key not in r.text
    assert {host for host, path, _ in seen} == {f"{p}-agent" for p in PREFIXES}
    assert all(path == "/agent/secret/shared" for _, path, _ in seen)
    assert bad.status_code == 422 and "zq9x-bad" not in bad.text


def test_the_instagram_picture_needs_no_login_and_nothing_else_is_public(client: TestClient) -> None:
    name, seen = "a" * 43, []

    def picture(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path))
        if request.url.path == f"/public/instagram/{name}.jpg":
            return httpx.Response(200, content=b"\xff\xd8\xff-picture", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    client.app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(picture))
    found = client.get(f"/public/instagram/{name}.jpg")
    assert found.status_code == 200 and found.headers["content-type"] == "image/jpeg"
    assert found.content.startswith(b"\xff\xd8\xff") and found.headers["cache-control"] == "no-store"
    assert seen == [("ad-agent", f"/public/instagram/{name}.jpg")]
    assert client.get("/public/instagram/short.jpg").status_code == 404  # a name that cannot be ours never reaches the agent
    assert client.get(f"/public/instagram/{'b' * 43}.jpg").status_code == 404  # a name the agent does not have
    assert len(seen) == 2
    assert client.get("/api/ad/studio/accounts").status_code == 401  # everything else still needs a login
