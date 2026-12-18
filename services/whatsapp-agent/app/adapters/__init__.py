"""WhatsApp providers: a mock for local work, and Meta's Cloud API."""
import uuid
from abc import abstractmethod

from cargoflow_shared.adapters import BaseAdapter


class WhatsAppProvider(BaseAdapter):
    @abstractmethod
    async def send_text(self, to: str, text: str) -> str:
        """Sends one text message and returns the provider's message id."""


class MockProvider(WhatsAppProvider):
    name = "mock"
    is_mock = True

    async def healthcheck(self) -> bool:
        return True

    async def send_text(self, to: str, text: str) -> str:
        return f"mock-out-{uuid.uuid4().hex}"


def make_provider(name: str) -> WhatsAppProvider:
    if name == "mock":
        return MockProvider()
    if name == "meta":
        from app.adapters.meta import MetaProvider

        return MetaProvider.from_env()
    raise ValueError(f"WHATSAPP_PROVIDER must be 'mock' or 'meta', got {name!r}")
