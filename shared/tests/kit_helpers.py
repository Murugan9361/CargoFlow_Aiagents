"""Builds throwaway agent kits on in-memory SQLite, with a fake provider and a real master key."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cargoflow_shared.agent_kit import AgentKit, AgentSpec, install
from cargoflow_shared.keystore import SecretBox
from cargoflow_shared.llm.providers import Completion, Usage
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
KEY = "sk-test-SECRETSECRETSECRET1234"


class FakeProvider:
    name = "anthropic"
    model = "claude-sonnet-5-5"
    is_mock = False

    def __init__(self, replies: list[dict[str, Any]], api_key: str) -> None:
        self.replies = replies
        self.api_key = api_key
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self, *, system: str, messages: Sequence[Any], schema: type, max_tokens: int
    ) -> Completion:
        self.calls.append({"system": system, "messages": list(messages)})
        data = self.replies.pop(0) if self.replies else {"summary": "ok"}
        from cargoflow_shared.llm.providers import _validate

        return Completion(_validate(schema, data), Usage(100, 50))  # same rejection as the real providers

    async def ping(self) -> None:
        return None


class Rig:
    def __init__(
        self, agent: str, *, redis: Any = None, prefix: str = "cargoflow", box: SecretBox | None = None
    ) -> None:
        class Base(DeclarativeBase):
            pass

        self.engine = create_engine(
            "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
        spec = AgentSpec(
            agent_id=agent,
            service=f"{agent}-agent",
            name=f"{agent.title()} Agent",
            prompt_dir=ROOT / "services" / f"{agent}-agent" / "prompts",
            tools=json.loads(
                (ROOT / "services" / f"{agent}-agent" / "prompts" / "chat_context.json").read_text()
            )["allowed_tools"],
        )
        self.replies: list[dict[str, Any]] = []
        self.providers: list[FakeProvider] = []

        def factory(provider: str, model: str, key: str) -> FakeProvider:
            fake = FakeProvider(self.replies, key)
            self.providers.append(fake)
            return fake

        self.box = box or SecretBox(Fernet.generate_key().decode())
        self.kit = AgentKit(
            spec,
            Base,
            engine=self.engine,
            box=self.box,
            redis=redis,
            provider_factory=factory,
            bus_prefix=prefix,
        )
        Base.metadata.create_all(self.engine)
        self.app = FastAPI()
        install(self.kit, self.app)
        self.client = TestClient(self.app)

    def put_key(self, key: str = KEY) -> None:
        assert self.client.put("/agent/secret", json={"api_key": key}).status_code == 200

    def session(self, lead_id: str | None = "lead-1", **extra: Any) -> str:
        return str(
            self.client.post("/chat/sessions", json={"title": "t", "lead_id": lead_id, **extra}).json()["id"]
        )

    def say(self, session_id: str, text: str) -> list[tuple[str, Any]]:
        response = self.client.post(f"/chat/sessions/{session_id}/messages", json={"content": text})
        assert response.status_code == 200, response.text
        return parse_sse(response.text)


def parse_sse(text: str) -> list[tuple[str, Any]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def names(events: list[tuple[str, Any]]) -> list[str]:
    return [e for e, _ in events]


def data(events: list[tuple[str, Any]], name: str) -> Any:
    return next(d for e, d in events if e == name)
