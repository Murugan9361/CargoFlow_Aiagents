from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.main import app

GROUP = {"category_id": "import-electronics"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("LLM_MODE", "mock")
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(app.state, "get_engine", lambda: engine)
    with TestClient(app) as client:
        yield client
    engine.dispose()


def test_catalog_matches_the_goods_list(client: TestClient) -> None:
    categories = client.get("/categories").json()
    directions = [c["direction"] for c in categories]
    assert (directions.count("import"), directions.count("export")) == (14, 15)
    electronics = next(c for c in categories if c["id"] == "import-electronics")
    assert electronics["products"] == ["Mobile phone parts", "Laptops", "LED panels", "Semiconductors"]
    assert electronics["mode"] == "air"


def test_all_products_ad_comes_first_with_ten_styles(client: TestClient) -> None:
    first = client.get("/categories").json()[0]
    assert (first["id"], first["direction"], len(first["products"])) == ("all-products", "both", 20)
    response = client.post("/drafts", json={"category_id": "all-products", "product": "Honeycomb"})
    assert response.status_code == 201
    assert "your goods" in response.json()["content"]["english"]["headline"]


def test_every_category_and_product_can_get_an_ad(client: TestClient) -> None:
    for category in client.get("/categories").json():
        for product in [None, *category["products"]]:
            body = {"category_id": category["id"], "product": product}
            assert client.post("/drafts", json=body).status_code == 201, body


def test_group_ad_has_english_tamil_and_hindi(client: TestClient) -> None:
    response = client.post("/drafts", json=GROUP)
    assert response.status_code == 201
    draft = response.json()
    assert draft["product"] is None
    assert draft["status"] == "draft"
    assert draft["copy_source"] == "mock"
    assert "CargoFlow" in draft["content"]["english"]["headline"]
    assert "சரக்கு" in draft["content"]["tamil"]["headline"]
    assert "माल" in draft["content"]["hindi"]["headline"]
    assert client.get("/drafts").json() == [draft]


def test_single_product_ad(client: TestClient) -> None:
    response = client.post("/drafts", json={**GROUP, "product": "Laptops"})
    assert response.status_code == 201
    assert "Laptops" in response.json()["content"]["english"]["headline"]


def test_unknown_category_and_product_are_refused(client: TestClient) -> None:
    assert client.post("/drafts", json={"category_id": "nope"}).status_code == 404
    assert client.post("/drafts", json={**GROUP, "product": "Bananas"}).status_code == 422
    assert client.get("/drafts").json() == []


@pytest.mark.parametrize(("action", "status"), [("approve", "approved"), ("reject", "rejected")])
def test_a_draft_is_decided_once(client: TestClient, action: str, status: str) -> None:
    draft_id = client.post("/drafts", json=GROUP).json()["id"]
    response = client.post(f"/drafts/{draft_id}/{action}")
    assert response.status_code == 200
    assert response.json()["status"] == status
    assert client.post(f"/drafts/{draft_id}/approve").status_code == 409
    assert client.post(f"/drafts/{draft_id}/reject").status_code == 409


def test_unknown_draft(client: TestClient) -> None:
    assert client.post("/drafts/999/approve").status_code == 404


def test_live_mode_without_a_key_saves_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert client.post("/drafts", json=GROUP).status_code == 502
    assert client.get("/drafts").json() == []
