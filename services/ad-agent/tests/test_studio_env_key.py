"""With no key stored in Settings, the studio uses OPENAI_API_KEY from infra/.env (fake keys, no network)."""
import asyncio
import base64

import httpx
import pytest

from app.studio import ai, photos, wording


class Kit:
    """An agent with no key stored in Settings, so its own provider is the mock one."""

    spent = []

    async def db(self, fn, *args):
        return fn(*args)

    def make_provider(self):
        return type("P", (), {"is_mock": True, "name": "mock"})()

    def cap_reason(self):
        return None

    def sync(self, fn):
        self.spent.append(fn)


def test_without_any_key_the_words_are_the_template(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _, source = asyncio.run(ai.write_concepts(wording.brief("food_beverage", "Mango pickle", "product", None, "instagram", "warm", "short"), Kit()))
    assert source == "mock"


def test_the_env_key_makes_the_ai_write_the_ad(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key-0123456789")
    used = {}

    class Fake:
        is_mock = False
        name = "openai"
        model = "m"

        async def complete(self, **kwargs):
            used["max_tokens"] = kwargs["max_tokens"]
            concepts = wording.template_concepts(wording.brief("food_beverage", "Mango pickle", "product", None, "instagram", "warm", "short"))
            return type("D", (), {"parsed": wording.Concepts(concepts=concepts), "usage": None})()

    monkeypatch.setattr(ai, "build_provider", lambda provider, model, key, **_: used.update(provider=provider, key=key) or Fake())
    _, source = asyncio.run(ai.write_concepts(wording.brief("food_beverage", "Mango pickle", "product", None, "instagram", "warm", "short"), Kit()))
    assert source == "live" and used["provider"] == "openai" and used["key"] == "fake-test-key-0123456789"
    assert used["max_tokens"] >= 16000


def test_the_env_key_makes_the_picture(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key-0123456789")
    monkeypatch.setenv("STUDIO_PHOTO_DIR", str(tmp_path))
    seen = {}

    class Client:
        def __init__(self, **_): ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_): ...

        async def post(self, url, **kwargs):
            seen["auth"] = kwargs["headers"]["Authorization"]
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"jpg").decode()}]})

    monkeypatch.setattr(photos.httpx, "AsyncClient", Client)
    assert asyncio.run(photos.make("Mango pickle", "Food", 0, Kit()))
    assert seen["auth"] == "Bearer fake-test-key-0123456789"


def test_no_env_key_and_no_stored_key_means_no_picture(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("STUDIO_PHOTO_DIR", str(tmp_path))
    assert asyncio.run(photos.make("Mango pickle", "Food", 0, Kit())) is None
