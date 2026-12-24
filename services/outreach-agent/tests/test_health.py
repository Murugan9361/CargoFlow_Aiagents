from fastapi.testclient import TestClient


def test_app_starts_and_health_is_ok(client: TestClient) -> None:
    """Starting runs the check that no lead is without a Research origin (the test database is empty)."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "outreach-agent"}
