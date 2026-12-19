"""The owner's chat answers from the lead data."""
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit.guards import contains_price

from app.kit import kit

from test_ai_intake import client, engine  # noqa: F401  (fixtures)


def test_prompt_holds_counts_duplicates_and_the_asked_chat(client: TestClient, engine: Engine) -> None:
    for phone in ("9000015001", "9000015002"):
        client.post("/leads", json={"phone": phone, "name": "Asha Test", "opted_in": True, "budget": "Rs 12 lakh"})
    with Session(engine) as s:
        s.add(kit.m.ChatMessage(session_id="x", role="user", content="what did asha test say?"))
        s.flush()
        text, _ = kit.system_prompt(s)
        data = text[text.index("## You are the owner's assistant"):]
    assert '"total_leads": 2' in data
    assert '"asha test": ["91' in data  # same name on two numbers
    assert '"budget": "12L"' in data and not contains_price(data)
    assert "### Conversation with Asha Test" in data
    assert kit.spec.detect_triggers is False


def test_reply_carries_suggested_next_questions() -> None:
    reply = kit.spec.reply_schema.model_validate({"summary": "ok", "follow_ups": ["Who declined?"]})
    assert reply.model_dump()["follow_ups"] == ["Who declined?"]
