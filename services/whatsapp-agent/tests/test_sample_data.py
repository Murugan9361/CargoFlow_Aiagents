"""The sample leads load through the real logic, without calling the model or other agents."""
from collections import Counter

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app import sample_data
from app.db import Base
from app.kit import kit


def test_fifty_sample_leads(monkeypatch) -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(kit, "resolve_key", lambda session: ("a saved key", "agent"))

    sample_data.load(engine)
    sample_data.load(engine)  # running it again replaces, never duplicates

    with Session(engine) as session:
        chats = session.scalars(select(m.Conversation)).all()
        assert len(chats) == 50
        assert Counter(c.lead["campaign"] for c in chats) == {
            "Sample ad campaign": 20, "Sample outreach campaign": 20, "Routing test": 10}
        states = Counter(c.state for c in chats)
        assert {"call_requested", "declined", "handed_off", "opted_out", "timing"} <= set(states)
        for conv in chats:
            outcome = sample_data.SAMPLES[int(conv.lead["lead_id"][-2:])][2][1]
            expected = {"call": "call_requested", "no_call": "declined", "price": "handed_off",
                        "person": "handed_off", "stop": "opted_out"}.get(outcome)
            if expected:
                assert conv.state == expected, (conv.name, conv.state)
        assert {c.language for c in chats} == {"en", "ta"}
        assert not session.scalars(select(m.Message).where(m.Message.status == "queued")).all()
        assert not session.scalars(select(m.OutboxEvent).where(m.OutboxEvent.published_at.is_(None))).all()
    assert kit.resolve_key(None) == ("a saved key", "agent")  # restored after loading
