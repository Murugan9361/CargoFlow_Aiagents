"""Sample conversations for trying the agent locally.

  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.sample_data
  docker compose -f infra/docker-compose.yml exec whatsapp-agent python -m app.sample_data --clear

Running it again replaces the samples. Their events are stored as already published,
so the Calling and Handoff agents never receive these fake leads.
"""
import asyncio
import sys

from sqlalchemy import event

from cargoflow_shared.db import make_engine, utcnow

from app import models as m
from app.adapters import MockProvider
from app.services import conversations

SAMPLES: list[tuple[str, list[str]]] = [
    ("Senthil Murugan", ["Hi, I saw your ad", "42", "Phone calls", "This month", "Yes, call me"]),
    ("Arun Kumar", ["Hello", "15 trucks", "WhatsApp groups with drivers", "Next week", "Sure"]),
    ("Priya Sundaram", ["Hi", "8", "Excel sheet"]),
    ("Imran Mohamed", ["Hi there", "120", "GPS from another company", "After March", "Not now"]),
    ("Deepa Raman", ["Hi", "STOP"]),
    ("Karthik Raja", ["Hello", "25", "What does it cost per truck?"]),
    ("Meena Perumal", ["Hi", "I want to talk to a person"]),
    ("முருகேசன்", ["வணக்கம்", "30 லாரிகள்", "போன் மூலம்", "இந்த மாதம்", "ஆம்"]),
    ("லட்சுமி", ["வணக்கம்", "12", "டிரைவர்களை அழைத்து"]),
    ("Rahul Verma", ["Hi, got your message"]),
]
PHONES = [f"9190000990{i:02d}" for i in range(len(SAMPLES))]


def _never_publish(mapper, connection, target: m.OutboxEvent) -> None:
    target.published_at = utcnow()


def main() -> None:
    engine = make_engine()
    for phone in PHONES:
        conversations.delete_person(engine, phone)
    if "--clear" in sys.argv:
        print("Sample conversations removed.")
        return

    event.listen(m.OutboxEvent, "before_insert", _never_publish)
    for phone, (name, texts) in zip(PHONES, SAMPLES, strict=True):
        for text in texts:
            conversations.receive(engine, phone, name, text, None)
    asyncio.run(conversations.send_pending(engine, MockProvider()))
    print(f"Added {len(SAMPLES)} sample conversations. See http://127.0.0.1:8004/demo")


if __name__ == "__main__":
    main()
