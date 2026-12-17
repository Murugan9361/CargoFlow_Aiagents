from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import PREFIXES, Settings
from app.main import create_app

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
