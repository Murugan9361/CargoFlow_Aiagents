import asyncio

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import models as m
from app.db import Base
from app.kit import kit


def test_chat_action_filters_leads(monkeypatch) -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(kit, "_engine", engine)
    with Session(engine) as s, s.begin():
        for i, (state, language) in enumerate([("declined", "en"), ("declined", "ta"), ("timing", "en")]):
            s.add(m.Conversation(phone=f"91900000000{i}", name=f"Lead {i}", state=state, language=language, answers={}))
    [action] = [a for a in kit.spec.actions if a.name == "list_leads"]

    def run(**args) -> str:
        return asyncio.run(action.handler(action.params.model_validate(args).model_dump()))["message"]

    assert run(status="declined").startswith("2 declined leads:") and "Lead 2" not in run(status="declined")
    assert run(status="declined", language="ta") == "1 declined leads: 1. Lead 1 (919000000001, declined)."
    assert run(status="waiting").startswith("1 waiting leads:")
    assert run(status="opted_out") == "No opted out leads found."
    assert run(search="lead 1") == "1 leads matching 'lead 1': 1. Lead 1 (919000000001, declined)."
    assert run(search="00002").startswith("1 leads matching") and run(search="nobody").startswith("No leads")
