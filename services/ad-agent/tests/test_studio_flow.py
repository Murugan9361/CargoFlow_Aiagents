"""Chat, approvals, posting and company isolation through the API."""
import asyncio
import base64
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.social import adapters
from app.studio import ai, creative, data, models, photos, service
from test_drafts import client  # noqa: F401

ANN = {"x-company-id": "a", "x-user": "ann"}
BOB = {"x-company-id": "a", "x-user": "bob"}
OTHER = {"x-company-id": "b", "x-user": "eve"}


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state, "studio_kit", None)


def make(client: TestClient, domain: str = "electronics", product: str = "Laptops", who=ANN, **extra) -> dict:
    body = {"domain": domain, "product": product, "poster_type": "product", **extra}
    response = client.post("/studio/ads", json=body, headers=who)
    assert response.status_code == 201, response.text
    return response.json()


def version(ad: dict) -> dict:
    return ad["versions"][0]


def clear(client: TestClient, ad: dict, who=ANN) -> None:
    url = f"/studio/versions/{version(ad)['version_id']}/review"
    for language in ("tamil", "hindi"):
        assert client.post(url, json={"language": language}, headers=who).status_code == 200


def approved(client: TestClient, **kwargs) -> int:
    ad = make(client, **kwargs)
    clear(client, ad)
    assert client.post(f"/studio/versions/{version(ad)['version_id']}/approve", headers=ANN).status_code == 200
    return version(ad)["version_id"]


def post(client: TestClient, version_id: int, *platforms: str, who=ANN, **extra):
    body = {"platforms": list(platforms), **extra}
    return client.post(f"/studio/versions/{version_id}/posts", json=body, headers=who)


def test_every_product_in_every_domain_produces_a_draft(client: TestClient) -> None:
    for domain, d in data.domains().items():
        for product in d["products"]:
            assert version(make(client, domain, product))["status"] == "draft"


def test_every_poster_type_produces_a_draft_and_a_poster_at_every_size(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(data, "testimonial", lambda product: {"quote": "Arrived well", "customer": "A customer"})
    for poster_type in data.poster_types():
        ad = make(client, poster_type=poster_type, season="diwali" if poster_type == "festival" else None)
        for size in data.platforms()["sizes"]:
            url = f"/studio/versions/{version(ad)['version_id']}/poster?size={size}"
            assert client.get(url, headers=ANN).json()["svg"].startswith("<svg")


def test_a_product_in_no_list_gets_an_ad_and_a_poster(client: TestClient) -> None:
    ad = make(client, "food_beverage" if "food_beverage" in data.domains() else "electronics", "Mango pickle")
    url = f"/studio/versions/{version(ad)['version_id']}/poster"
    assert "MANGO PICKLE" in client.get(url, headers=ANN).json()["svg"]


def test_chat_builds_an_ad_for_a_product_the_ai_read(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(message, kit):
        return {"product": "Mango pickle", "domain": "electronics", "custom_product": "Mango pickle"}

    monkeypatch.setattr(ai, "read_request", read)
    answer = client.post("/studio/chat", json={"message": "advertise my mango pickle"}, headers=ANN).json()
    assert answer["ad"]["product"] == "Mango pickle" and "question" not in answer
    monkeypatch.setattr(ai, "read_request", lambda *_: pytest.fail("a follow-up names no new product"))
    again = client.post("/studio/chat", json={"message": "make it shorter", "slots": answer["slots"],
                                              "ad_id": answer["ad_id"]}, headers=ANN).json()
    assert again["ad"]["product"] == "Mango pickle" and len(again["ad"]["versions"]) == 2


def test_ads_still_work_when_the_ai_fails(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def down(*_):
        raise RuntimeError("OpenAI returned HTTP 429")

    monkeypatch.setattr(ai, "write_concepts", down)
    ad = make(client, "beauty_care", "Perfume")
    assert version(ad)["source"] == "mock" and version(ad)["content"]["best"]["english"]["headline"]
    assert ai._plain_read("generate a perfume advertisement")["product"] == "perfume"
    assert ai._plain_read("make an ad for my silk sarees please")["product"] == "silk sarees"
    assert ai._plain_read("make it shorter") is None


def test_a_picture_is_made_once_and_shown_on_the_poster(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    calls = []

    class Kit:
        async def db(self, fn, *args):
            return fn(*args)

        def make_provider(self):
            return type("P", (), {"is_mock": False, "name": "openai"})()

        def cap_reason(self):
            return None

        def resolve_key(self):
            return "k", "agent"

    class Client:
        def __init__(self, **_): ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_): ...

        async def post(self, url, **kwargs):
            calls.append(kwargs["json"]["prompt"])
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"jpg").decode()}]})

    monkeypatch.setenv("STUDIO_PHOTO_DIR", str(tmp_path))
    monkeypatch.setattr(photos.httpx, "AsyncClient", Client)
    first = asyncio.run(photos.make("Mango pickle", "Food", 0, Kit()))
    assert first and asyncio.run(photos.make("Mango pickle", "Food", 0, Kit())) == first
    assert len(calls) == 1 and "Mango pickle" in calls[0]
    assert creative.photo("electronics", "Mango pickle", first).endswith(base64.b64encode(b"jpg").decode())
    monkeypatch.setenv("STUDIO_PHOTO_DAILY_LIMIT", "1")
    assert asyncio.run(photos.make("Lime pickle", "Food", 0, Kit())) is None and len(calls) == 1


def test_a_testimonial_needs_written_approval_and_unready_domains_are_refused(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"domain": "electronics", "product": "Laptops", "poster_type": "testimonial"}
    assert client.post("/studio/ads", json=body).status_code == 422
    empty = "insurance"
    monkeypatch.setitem(data.domains()[empty], "products", [])
    body = {"domain": empty, "product": "x", "poster_type": "product"}
    assert client.post("/studio/ads", json=body).status_code == 422


def test_tamil_and_hindi_are_blocked_until_reviewed(client: TestClient) -> None:
    vid = version(make(client))["version_id"]
    approve = f"/studio/versions/{vid}/approve"
    assert client.post(approve, headers=ANN).status_code == 409
    client.post(f"/studio/versions/{vid}/review", json={"language": "tamil"}, headers=ANN)
    assert client.post(approve, headers=ANN).status_code == 409
    client.post(f"/studio/versions/{vid}/review", json={"language": "hindi"}, headers=ANN)
    done = version(client.post(approve, headers=ANN).json())
    assert done["status"] == "approved" and done["approved_by"] == "ann" and done["approved_at"]


def test_regulated_domains_need_two_approvers(client: TestClient) -> None:
    ad = make(client, "healthcare", data.domains()["healthcare"]["products"][0])
    clear(client, ad)
    url = f"/studio/versions/{version(ad)['version_id']}/approve"
    assert version(client.post(url, headers=ANN).json())["status"] == "pending_second"
    assert client.post(url, headers=ANN).status_code == 409
    assert post(client, version(ad)["version_id"], "facebook").status_code == 409
    assert version(client.post(url, headers=BOB).json())["status"] == "approved"


def test_an_edit_blocks_the_old_approval(client: TestClient) -> None:
    ad = make(client)
    clear(client, ad)
    old = version(ad)["version_id"]
    client.post(f"/studio/versions/{old}/approve", headers=ANN)
    edit = {"language": "english", "headline": "Laptops for your team",
            "primary_text": "Talk to CargoFlow about Laptops.", "cta": "Message us"}
    new = version(client.post(f"/studio/ads/{ad['ad_id']}/edit", json=edit, headers=ANN).json())
    assert new["number"] == 2 and new["status"] == "draft" and not new["approvals"]
    assert post(client, old, "facebook").status_code == 409
    bad = {**edit, "primary_text": "Guaranteed lowest price"}
    assert client.post(f"/studio/ads/{ad['ad_id']}/edit", json=bad, headers=ANN).status_code == 422


def test_reject_keeps_the_reason(client: TestClient) -> None:
    vid = version(make(client))["version_id"]
    response = client.post(f"/studio/versions/{vid}/reject", json={"reason": "Wrong picture"}, headers=ANN)
    assert version(response.json())["reject_reason"] == "Wrong picture"
    assert post(client, vid, "facebook").status_code == 409


@pytest.fixture(autouse=True)
def _fresh_google_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.social import google_business

    monkeypatch.setattr(adapters, "_google", google_business.GoogleBusinessAdapter())  # it remembers versions it sent


@pytest.mark.parametrize("platform", list(data.platforms()["platforms"]))
def test_each_adapter_in_dry_run_posts_nothing_and_logs_the_payload(client: TestClient, caplog, monkeypatch, platform) -> None:
    def no_network(*args, **kwargs):
        raise AssertionError("an adapter tried to use the network")

    monkeypatch.setattr("httpx.AsyncClient.send", no_network)
    monkeypatch.setattr("socket.socket.connect", no_network)
    vid = approved(client, poster_type="video_teaser")
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        response = post(client, vid, platform)
    row = version(response.json())["posts"][0]
    assert (row["status"], row["link"]) == ("dry_run", None)
    assert row["payload"]["version_id"] == vid and "nothing posted" in caplog.text


def test_google_business_dry_run_is_accepted_while_the_account_is_not_verified(client: TestClient, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        row = version(post(client, approved(client), "google_business").json())["posts"][0]
    assert (row["status"], row["link"]) == ("dry_run", None)
    assert "nothing posted" in caplog.text and "not_verified" in caplog.text


def test_google_business_is_blocked_again_when_the_unverified_allowance_is_off(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(adapters, "GOOGLE_UNVERIFIED_DRY_RUN", False)
    row = version(post(client, approved(client), "google_business").json())["posts"][0]
    assert row["status"] == "failed" and "not verified" in row["error"]


def test_the_unverified_allowance_never_applies_outside_dry_run(monkeypatch) -> None:
    monkeypatch.setattr(adapters, "DRY_RUN", False)
    with pytest.raises(RuntimeError, match="not verified"):
        adapters.get_adapter("google_business")._post_google({"version_id": 1, "text": "x"})


def test_google_business_once_verified_only_logs(client: TestClient, caplog, monkeypatch) -> None:
    from app.social import google_business

    monkeypatch.setattr(adapters, "_google", google_business.GoogleBusinessAdapter(
        {"platform": "google_business_profile", "account_id": "1", "status": "verified", "owner_email": "o@example.com"}))
    with caplog.at_level(logging.INFO, logger="social.dryrun"):
        row = version(post(client, approved(client), "google_business").json())["posts"][0]
    assert (row["status"], row["link"]) == ("dry_run", None) and "nothing posted" in caplog.text


def test_the_accounts_endpoint_lists_google_without_any_secret(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_ID", "id-value-xyz")
    monkeypatch.setenv("GOOGLE_BUSINESS_CLIENT_SECRET", "secret-value-xyz")
    response = client.get("/studio/accounts", headers=ANN)
    assert response.status_code == 200
    assert [a["platform"] for a in response.json()] == ["google_business_profile", "meta", "instagram"]
    google = response.json()[0]
    assert (google["status"], google["credentials_set"]) == ("not_verified", True)
    assert "xyz" not in response.text


def test_duplicate_posts_are_blocked(client: TestClient) -> None:
    vid = approved(client)
    assert post(client, vid, "facebook").status_code == 200
    assert post(client, vid, "facebook").status_code == 409


def test_only_approved_versions_reach_an_adapter(client: TestClient, monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(adapters.Adapter, "post", lambda self, payload: calls.append(self.platform) or "id")
    vid = version(make(client))["version_id"]
    assert post(client, vid, "facebook").status_code == 409 and not calls
    assert post(client, approved(client), "facebook").status_code == 200 and calls == ["facebook"]


def test_a_failed_post_is_retried_twice_then_shows_the_reason(client: TestClient, monkeypatch) -> None:
    calls: list[int] = []

    def fail(self, payload):
        calls.append(1)
        raise ConnectionError("platform is down")

    monkeypatch.setattr(adapters.Adapter, "post", fail)
    row = version(post(client, approved(client), "linkedin").json())["posts"][0]
    assert (row["status"], row["attempts"], row["error"], len(calls)) == ("failed", 3, "platform is down", 3)


def test_scheduled_posts_wait_until_they_are_due(client: TestClient) -> None:
    response = post(client, approved(client), "facebook", schedule_at="2099-01-01T00:00:00Z")
    assert version(response.json())["posts"][0]["status"] == "scheduled"
    with Session(app.state.get_engine()) as s:
        assert service.send_due(s) == 0
        s.query(models.StudioPost).update({"scheduled_at": service.now()})
        s.commit()
        assert service.send_due(s) == 1
        assert s.query(models.StudioPost).one().status == "dry_run"


def test_one_company_cannot_see_anothers_records(client: TestClient) -> None:
    ad = make(client)
    vid = version(ad)["version_id"]
    draft = client.post("/drafts", json={"category_id": "import-electronics"}, headers=ANN).json()
    assert client.get("/studio/ads", headers=OTHER).json() == []
    assert client.get("/drafts", headers=OTHER).json() == []
    assert client.get(f"/studio/ads/{ad['ad_id']}", headers=OTHER).status_code == 404
    assert client.get(f"/studio/versions/{vid}/poster", headers=OTHER).status_code == 404
    assert client.post(f"/studio/versions/{vid}/approve", headers=OTHER).status_code == 404
    assert post(client, vid, "facebook", who=OTHER).status_code == 404
    assert client.post(f"/drafts/{draft['id']}/approve", headers=OTHER).status_code == 404
    body = {"message": "shorter", "ad_id": ad["ad_id"]}
    assert client.post("/studio/chat", json=body, headers=OTHER).status_code == 404


def talk(client: TestClient, message: str, **extra) -> dict:
    response = client.post("/studio/chat", json={"message": message, **extra}, headers=ANN)
    assert response.status_code == 200, response.text
    return response.json()


def test_chat_asks_one_question_with_two_to_four_choices(client: TestClient) -> None:
    answer = talk(client, "I want an advertisement")
    assert answer["question"]["key"] == "domain" and 2 <= len(answer["question"]["choices"]) <= 4
    assert talk(client, "an electronics ad please")["question"]["key"] == "product"
    assert client.get("/studio/ads", headers=ANN).json() == []


def test_chat_builds_a_poster_and_takes_follow_ups(client: TestClient) -> None:
    answer = talk(client, "Make a Diwali poster for laptops on Instagram")
    assert answer["ad"]["poster_type"] == "festival" and answer["ad"]["season"] == "diwali"
    assert answer["ad"]["channel"].startswith("instagram") and "mock mode" in answer["reply"]
    ad_id = answer["ad_id"]
    for message, check in [
        ("shorter", lambda v: v["content"]["brief"]["length"] == "shorter"),
        ("more urgent", lambda v: v["content"]["best"]["name"] == "urgent"),
        ("change the picture", lambda v: v["content"]["variant"] == 1),
        ("change it to a tips poster", lambda v: v["content"]["brief"]["poster_type"] == "tips"),
    ]:
        answer = talk(client, message, ad_id=ad_id, slots=answer["slots"])
        assert answer["ad_id"] == ad_id and check(version(answer["ad"])), message


@pytest.mark.parametrize(("message", "language"), [("Laptops சலுகை விளம்பரம்", "tamil"), ("Laptops के लिए दिवाली पोस्टर", "hindi")])
def test_chat_replies_in_the_customers_language(client: TestClient, message: str, language: str) -> None:
    answer = talk(client, message)
    assert answer["language"] == language and answer["ad"]["product"] == "Laptops"


def test_chat_says_to_be_added_for_a_domain_without_products(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(data.domains()["insurance"], "products", [])
    assert "to be added" in talk(client, "an insurance ad")["reply"]


def test_a_saved_draft_gets_one_poster_version_and_shares_its_status(client: TestClient) -> None:
    body = {"category_id": "import-electronics", "product": "Laptops"}
    draft = client.post("/drafts", json=body, headers=ANN).json()
    url = f"/studio/drafts/{draft['id']}"
    ad = client.post(url, headers=ANN).json()
    assert client.post(url, headers=ANN).json()["ad_id"] == ad["ad_id"]
    assert client.post(url, headers=OTHER).status_code == 404
    clear(client, ad)
    assert client.post(f"/studio/versions/{version(ad)['version_id']}/approve", headers=ANN).status_code == 200
    assert client.get("/drafts", headers=ANN).json()[0]["status"] == "approved"


def test_a_company_wide_draft_gets_a_poster_too(client: TestClient) -> None:
    body = {"category_id": "all-products", "product": "The Planet"}
    draft = client.post("/drafts", json=body, headers=ANN).json()
    ad = client.post(f"/studio/drafts/{draft['id']}", headers=ANN).json()
    url = f"/studio/versions/{version(ad)['version_id']}/poster"
    assert client.get(url, headers=ANN).json()["svg"].startswith("<svg")


def test_a_page_or_chat_draft_gets_one_poster_and_shares_its_status(client: TestClient) -> None:
    category = client.get("/categories", headers=ANN).json()[0]
    body = {"category_id": category["id"], "product": category["products"][0]}
    draft = client.post("/drafts", json=body, headers=ANN).json()["id"]
    ad = client.post(f"/studio/drafts/{draft}", headers=ANN).json()
    assert client.post(f"/studio/drafts/{draft}", headers=ANN).json()["ad_id"] == ad["ad_id"]
    assert client.post(f"/studio/drafts/{draft}", headers=OTHER).status_code == 404
    clear(client, ad)
    for user in (ANN, BOB)[: version(ad)["approvals_needed"]]:
        assert client.post(f"/studio/versions/{version(ad)['version_id']}/approve", headers=user).status_code == 200
    assert client.get("/drafts", headers=ANN).json()[0]["status"] == "approved"


def test_chat_brings_up_the_written_ad_for_a_product(client: TestClient) -> None:
    answer = talk(client, "an ad for help desk")
    assert "question" not in answer, answer
    best = version(answer["ad"])["content"]["best"]
    assert best["english"]["headline"] == "Stuck? There's a desk for that."
    assert best["tamil"]["cta"] == "WhatsApp செய்யுங்கள்"
