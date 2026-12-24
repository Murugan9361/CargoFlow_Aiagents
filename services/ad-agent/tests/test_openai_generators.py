"""Copy and poster generators. Every test but the last uses a fake transport: no network, no cost."""
import base64
import copy as copylib
import io
import json
import logging
import os

import httpx
import pytest
from PIL import Image

from app import config, copy_generator, openai_client, poster_generator

FAKE_KEY = "fake-test-key-not-real-0123456789"


def entry(**over):
    base = {"headline": "Sip. Smile. Repeat.", "tagline": "Hydration with a wink", "body": "Fill it, flip it, fly through the day.", "call_to_action": "Grab yours"}
    return {**base, **over}


GOOD = {"en": entry(), "ta": entry(headline="குடி. சிரி. மீண்டும்."), "hi": entry(headline="पियो. मुस्कुराओ. दोहराओ.")}


def png_b64(size=(64, 64)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 90, 160)).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(openai_client, "sleep", lambda s: waits.append(s))
    waits.clear()
    yield
    monkeypatch.setattr(openai_client, "transport", None)


waits: list[float] = []


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


@pytest.fixture
def nokey(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def serve(monkeypatch, *replies):
    """Fake OpenAI: each call gets the next reply (status, json). Returns the list of requests seen."""
    seen: list[httpx.Request] = []
    queue = list(replies)

    def handler(request):
        seen.append(request)
        status, body = queue.pop(0) if len(queue) > 1 else queue[0]
        return httpx.Response(status, json=body)

    monkeypatch.setattr(openai_client, "transport", httpx.MockTransport(handler))
    return seen


def chat(copy):
    return 200, {"choices": [{"message": {"content": json.dumps(copy)}}]}


# ---- mock mode -------------------------------------------------------------------------------------------

def test_copy_runs_in_mock_mode_without_a_key_and_says_so(nokey):
    result = copy_generator.generate_ad_copy("eco-friendly water bottle", "young adults", "playful")
    assert result["meta"] == {"mock": True, "label": "template text (mock mode)", "model": None}
    assert set(result) == {"en", "ta", "hi", "meta"}
    assert all(result["en"][f] for f in copy_generator.FIELDS)


def test_the_placeholder_from_env_example_counts_as_no_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "your-key-here")
    assert config.mock_mode()


def test_poster_runs_in_mock_mode_and_the_flow_still_finishes(nokey):
    bg = poster_generator.generate_poster("a bottle", "1024x1024")
    assert Image.open(bg).size == (1024, 1024)
    done = poster_generator.compose_posters(bg, copy_generator.generate_ad_copy("bottle", "adults", "calm"))
    assert done["mock"] and done["label"] == "template poster (mock mode)"
    assert Image.open(done["en"]).size == (1024, 1024)


def test_mock_mode_makes_no_network_call(nokey, monkeypatch):
    seen = serve(monkeypatch, (500, {}))
    copy_generator.generate_ad_copy("bottle", "adults", "calm")
    poster_generator.generate_poster("a bottle")
    assert seen == []


# ---- copy ------------------------------------------------------------------------------------------------

def test_copy_has_three_languages_and_marks_tamil_and_hindi_for_review(key, monkeypatch):
    serve(monkeypatch, chat(GOOD))
    result = copy_generator.generate_ad_copy("eco-friendly water bottle", "young adults", "playful")
    assert result["meta"]["mock"] is False and result["meta"]["model"] == config.OPENAI_TEXT_MODEL
    assert result["ta"]["needs_native_review"] is True and result["hi"]["needs_native_review"] is True
    assert "needs_native_review" not in result["en"]
    assert result["en"]["headline"] == "Sip. Smile. Repeat."


def test_the_request_asks_for_json_only_with_the_configured_model_and_limits(key, monkeypatch):
    seen = serve(monkeypatch, chat(GOOD))
    copy_generator.generate_ad_copy("eco-friendly water bottle", "young adults", "playful")
    body = json.loads(seen[0].content)
    assert body["model"] == config.OPENAI_TEXT_MODEL
    assert body["response_format"] == {"type": "json_object"}
    brief = body["messages"][1]["content"]
    assert "headline 40" in brief and "body 125" in brief and "call_to_action 20" in brief
    assert "creative" in body["messages"][0]["content"] and "catchy" in body["messages"][0]["content"]


@pytest.mark.parametrize("bad", [
    entry(headline="x" * 41),
    entry(tagline="y" * 61),
    entry(body="z" * 126),
    entry(call_to_action="c" * 21),
    entry(headline=""),
    entry(body="Now only $5 for you"),
    entry(body="Save 20 percent today"),
    entry(tagline="100% guaranteed to work"),
    entry(headline="The best in the world"),
    entry(tagline="Clinically proven"),
    entry(body="Free delivery in 2 days"),
])
def test_bad_copy_is_rejected(bad):
    copy = copylib.deepcopy(GOOD)
    copy["en"] = bad
    assert copy_generator.validate(copy, "eco-friendly water bottle young adults playful")


def test_a_missing_key_or_language_is_rejected():
    assert copy_generator.validate({"en": GOOD["en"]}, "")
    broken = copylib.deepcopy(GOOD)
    del broken["hi"]["tagline"]
    assert copy_generator.validate(broken, "")
    assert copy_generator.validate("nope", "")


def test_numbers_from_the_brief_are_allowed():
    copy = copylib.deepcopy(GOOD)
    copy["en"]["headline"] = "Gen 2 never looked so good"
    assert copy_generator.validate(copy, "Gen 2 bottle")[:] == []
    assert copy_generator.validate(copy, "bottle")


def test_failed_validation_is_retried_once_with_the_problems_then_succeeds(key, monkeypatch):
    bad = copylib.deepcopy(GOOD)
    bad["en"]["body"] = "Only $5 today"
    seen = serve(monkeypatch, chat(bad), chat(GOOD))
    result = copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert len(seen) == 2 and result["en"]["headline"] == "Sip. Smile. Repeat."
    assert "rejected" in json.loads(seen[1].content)["messages"][1]["content"]


def test_failed_validation_twice_is_a_clear_error_and_not_a_third_call(key, monkeypatch):
    bad = copylib.deepcopy(GOOD)
    bad["en"]["body"] = "Only $5 today"
    seen = serve(monkeypatch, chat(bad))
    with pytest.raises(copy_generator.CopyError, match="did not pass the checks"):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert len(seen) == 2


def test_not_json_is_retried_then_reported(key, monkeypatch):
    seen = serve(monkeypatch, (200, {"choices": [{"message": {"content": "sure! here is your ad"}}]}))
    with pytest.raises(copy_generator.CopyError):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert len(seen) == 2


def test_empty_inputs_are_refused(key):
    with pytest.raises(copy_generator.CopyError):
        copy_generator.generate_ad_copy("", "adults", "calm")


def test_the_limits_come_from_the_platform_config_file():
    assert copy_generator.limits() == {"headline": 40, "tagline": 60, "body": 125, "call_to_action": 20}


# ---- errors ----------------------------------------------------------------------------------------------

def test_rate_limit_backs_off_1_2_4_seconds_then_gives_a_clear_message(key, monkeypatch):
    seen = serve(monkeypatch, (429, {"error": {"code": "rate_limit_exceeded", "message": "slow down"}}))
    with pytest.raises(copy_generator.CopyError, match="busy right now"):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert waits == [1, 2, 4] and len(seen) == 4


def test_rate_limit_then_success_returns_the_copy(key, monkeypatch):
    serve(monkeypatch, (429, {"error": {"code": "rate_limit_exceeded"}}), chat(GOOD))
    assert copy_generator.generate_ad_copy("bottle", "adults", "calm")["en"]["headline"]
    assert waits == [1]


def test_content_policy_rejection_is_explained_and_never_retried(key, monkeypatch):
    seen = serve(monkeypatch, (400, {"error": {"code": "content_policy_violation", "message": "blocked"}}))
    with pytest.raises(openai_client.PolicyRejected, match="content policy"):
        poster_generator.generate_poster("something not allowed")
    assert len(seen) == 1 and waits == []


def test_content_policy_rejection_in_copy_is_reported_without_retry(key, monkeypatch):
    seen = serve(monkeypatch, (400, {"error": {"code": "moderation_blocked", "message": "x"}}))
    with pytest.raises(copy_generator.CopyError, match="content policy"):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert len(seen) == 1


def test_bad_key_and_no_credit_have_clear_messages(key, monkeypatch):
    serve(monkeypatch, (401, {"error": {"code": "invalid_api_key"}}))
    with pytest.raises(copy_generator.CopyError, match="did not accept the API key"):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    serve(monkeypatch, (429, {"error": {"code": "credit_balance_exhausted"}}))
    with pytest.raises(copy_generator.CopyError, match="no credit"):
        copy_generator.generate_ad_copy("bottle", "adults", "calm")


def test_the_key_is_sent_in_the_header_only_and_never_logged_or_shown(key, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    seen = serve(monkeypatch, (429, {"error": {"code": "rate_limit_exceeded", "message": f"key {FAKE_KEY}"}}))
    with pytest.raises(copy_generator.CopyError) as err:
        copy_generator.generate_ad_copy("bottle", "adults", "calm")
    assert seen[0].headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in str(err.value) and FAKE_KEY not in caplog.text
    assert FAKE_KEY not in seen[0].content.decode()


# ---- poster ----------------------------------------------------------------------------------------------

def test_poster_is_saved_as_png_in_the_output_folder(key, monkeypatch):
    seen = serve(monkeypatch, (200, {"data": [{"b64_json": png_b64()}]}))
    path = poster_generator.generate_poster("a bottle on a beach", "1024x1536")
    assert path.endswith(".png") and os.path.dirname(path) == str(config.OUTPUT_DIR)
    assert Image.open(path).size == (64, 64)
    body = json.loads(seen[0].content)
    assert body["model"] == config.OPENAI_IMAGE_MODEL and body["size"] == "1024x1536" and body["output_format"] == "png"


def test_unknown_size_and_empty_prompt_are_refused(key):
    with pytest.raises(ValueError):
        poster_generator.generate_poster("x", "10x10")
    with pytest.raises(openai_client.OpenAIError):
        poster_generator.generate_poster("   ")


def test_an_answer_without_a_picture_is_a_clear_error(key, monkeypatch):
    serve(monkeypatch, (200, {"data": []}))
    with pytest.raises(openai_client.OpenAIError, match="no picture"):
        poster_generator.generate_poster("a bottle")


def test_the_prompt_asks_for_a_background_only_with_no_text_and_stays_short():
    prompt = poster_generator.build_poster_prompt("Sip. Smile. Repeat." * 20, "Hydration with a wink")
    assert "no text" in prompt.lower() and "no letters" in prompt.lower()
    assert len(prompt) < 600


def test_english_words_are_drawn_over_the_picture_and_tamil_hindi_wait(key, tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (512, 512), (200, 200, 200)).save(bg)
    done = poster_generator.compose_posters(str(bg), copylib.deepcopy({**GOOD, "ta": {**GOOD["ta"], "needs_native_review": True}, "hi": {**GOOD["hi"], "needs_native_review": True}}))
    assert done["en"].endswith("-en.png") and "ta" not in done and "hi" not in done
    assert set(done["pending"]) == {"ta", "hi"} and "native review" in done["pending"]["ta"]
    flat = Image.open(bg).convert("L").tobytes()
    drawn = Image.open(done["en"]).convert("L").tobytes()
    assert flat != drawn  # the words and the dark fade changed the picture


# ---- config ----------------------------------------------------------------------------------------------

def test_library_pictures_are_off_by_default(monkeypatch):
    monkeypatch.delenv("USE_LIBRARY_PICTURES", raising=False)
    assert config.use_library_pictures() is False
    monkeypatch.setenv("USE_LIBRARY_PICTURES", "true")
    assert config.use_library_pictures() is True


def test_models_are_set_in_config_not_in_the_generators():
    for module in (copy_generator, poster_generator, openai_client):
        text = open(module.__file__, encoding="utf-8").read()
        assert "gpt-" not in text
    assert config.OPENAI_TEXT_MODEL and config.OPENAI_IMAGE_MODEL


# ---- one real call (costs money) ---------------------------------------------------------------------------

@pytest.mark.skipif(os.environ.get("RUN_LIVE_TESTS") != "1", reason="set RUN_LIVE_TESTS=1 to spend real money")
def test_live_ad_for_a_water_bottle():
    assert not config.mock_mode(), "RUN_LIVE_TESTS=1 needs OPENAI_API_KEY"
    result = copy_generator.generate_ad_copy("eco-friendly water bottle", "young adults", "playful")
    print("\n" + json.dumps(result, ensure_ascii=False, indent=2))
    prompt = poster_generator.build_poster_prompt(result["en"]["headline"], result["en"]["tagline"])
    background = poster_generator.generate_poster(prompt, "1024x1024")
    posters = poster_generator.compose_posters(background, result)
    print("background:", background, "\nposter (English):", posters["en"], "\npending:", posters["pending"])
    assert not copy_generator.validate(result, "eco-friendly water bottle young adults playful")
    assert os.path.isfile(posters["en"])
