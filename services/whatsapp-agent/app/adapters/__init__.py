"""WhatsApp providers. Only the mock exists so far; Meta Cloud API or Twilio plug in here."""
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
    raise ValueError(f"Unknown WHATSAPP_PROVIDER {name!r}; only 'mock' is implemented")
