"""Approved FAQs, the approved first message and what the AI notes for the sales team."""
from fastapi.testclient import TestClient

from app.services.flow import detect_language

from test_ai_intake import FakeModel, client, engine, model, say  # noqa: F401  (fixtures)


def test_only_approved_faqs_reach_the_model(client: TestClient, model: FakeModel) -> None:
    seen: list[str] = []
    complete = model.complete

    async def spy(**kwargs):
        seen.append(kwargs["system"])
        return await complete(**kwargs)

    model.complete = spy
    faq = client.post("/faqs", json={"question": "Do you ship to Dubai?", "answer": "Yes, by sea."}).json()
    say(client, "hello there friend")
    assert "Yes, by sea." not in seen[-1]
    client.put(f"/faqs/{faq['id']}", json={**faq, "approved": True})
    say(client, "hello again friend")
    assert "Yes, by sea." in seen[-1]
    assert client.post("/faqs", json={"question": "Cost?", "answer": "Rs 5000"}).status_code == 422


def test_notes_and_unanswered_questions(client: TestClient, model: FakeModel) -> None:
    model.answer = {"reply": "A colleague will confirm.", "answered": False, "summary": "Exports garments.",
                    "next_step": "Confirm customs help.", "interest_level": "high"}
    say(client, "do you handle customs")
    (row,) = client.get("/progress").json()
    assert (row["interest"], row["summary"], row["next_step"]) == ("high", "Exports garments.", "Confirm customs help.")
    assert client.get("/faqs").json()["unanswered"] == ["do you handle customs"]


def test_first_message_is_used_once_approved(client: TestClient) -> None:
    assert client.put("/first-message/en", json={"text": "Hi{name}"}).status_code == 422  # no STOP
    assert client.put("/first-message/en", json={"text": "Hello{name}. Reply STOP to opt out."}).json()["custom"]
    client.post("/leads", json={"phone": "9000014001", "name": "Asha Test", "opted_in": True})
    (row,) = client.get("/conversations").json()
    first = client.get(f"/conversations/{row['id']}").json()["messages"][0]["text"]
    assert first == "Hello Asha. Reply STOP to opt out."
    assert client.put("/first-message/en", json={"text": ""}).json()["custom"] is False


def test_language_follows_a_sentence_not_a_word() -> None:
    assert detect_language("ok", "ta") == "ta"
    assert detect_language("please reply in English", "ta") == "en"
    assert detect_language("வணக்கம்", "en") == "ta"
