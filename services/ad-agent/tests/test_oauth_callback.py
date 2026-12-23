"""The Google OAuth callback exists, answers with the fixed page and does nothing with the code."""
from fastapi.testclient import TestClient

from app.main import app

PAGE_TEXT = "Google Business Profile: callback received (not verified)"


def test_the_callback_route_exists() -> None:
    assert any(getattr(r, "path", None) == "/oauth/google/callback" and "GET" in r.methods for r in app.routes)


def test_it_accepts_a_code_and_returns_the_simple_page() -> None:
    with TestClient(app) as client:
        response = client.get("/oauth/google/callback", params={"code": "4/abc-secret-code"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert PAGE_TEXT in response.text
    assert "abc-secret-code" not in response.text  # the code is never echoed


def test_it_also_answers_without_a_code() -> None:
    with TestClient(app) as client:
        assert PAGE_TEXT in client.get("/oauth/google/callback", params={"error": "access_denied"}).text


META_TEXT = "Meta: callback received (not verified)"


def test_the_meta_callback_route_exists() -> None:
    assert any(getattr(r, "path", None) == "/oauth/meta/callback" and "GET" in r.methods for r in app.routes)


def test_the_meta_callback_accepts_a_code_and_returns_the_simple_page() -> None:
    with TestClient(app) as client:
        response = client.get("/oauth/meta/callback", params={"code": "AQD-secret-code", "state": "x"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert META_TEXT in response.text
    assert "secret-code" not in response.text  # the code is never echoed


def test_the_meta_callback_also_answers_without_a_code() -> None:
    with TestClient(app) as client:
        assert META_TEXT in client.get("/oauth/meta/callback", params={"error": "access_denied"}).text


INSTAGRAM_TEXT = "Instagram: callback received (not verified)"


def test_the_instagram_flow_gets_the_instagram_page_on_the_same_route() -> None:
    with TestClient(app) as client:
        for state in ("instagram", "Instagram:abc123"):
            response = client.get("/oauth/meta/callback", params={"code": "AQD-secret-code", "state": state})
            assert response.status_code == 200 and INSTAGRAM_TEXT in response.text
            assert "secret-code" not in response.text and "abc123" not in response.text  # neither is echoed


def test_another_or_no_state_still_gets_the_meta_page() -> None:
    with TestClient(app) as client:
        for params in ({"code": "x"}, {"code": "x", "state": "facebook"}, {"code": "x", "state": ""}):
            text = client.get("/oauth/meta/callback", params=params).text
            assert META_TEXT in text and INSTAGRAM_TEXT not in text
