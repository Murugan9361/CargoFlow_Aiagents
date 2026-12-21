"""Sending through Meta's WhatsApp Cloud API."""
import os

import httpx

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import WhatsAppProvider

# Meta error codes for rate limiting. They can arrive with HTTP 400.
RATE_LIMIT_CODES = {4, 80007, 130429, 131048, 131056}


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is not set (see services/whatsapp-agent/.env.meta.example)")
    return value


class MetaProvider(WhatsAppProvider):
    name = "meta"

    def __init__(
        self,
        token: str,
        phone_number_id: str,
        version: str = "v27.0",
        base_url: str = "https://graph.facebook.com",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.phone_number_id = phone_number_id
        self._client = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/{version}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
            transport=transport,
        )

    @classmethod
    def from_env(cls) -> "MetaProvider":
        return cls(
            required_env("META_ACCESS_TOKEN"),
            required_env("META_PHONE_NUMBER_ID"),
            os.environ.get("META_API_VERSION") or "v27.0",
            os.environ.get("META_API_BASE") or "https://graph.facebook.com",
        )

    async def healthcheck(self) -> bool:
        try:
            return (await self._client.get(f"/{self.phone_number_id}")).is_success
        except httpx.HTTPError:
            return False

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send_text(self, to: str, text: str) -> str:
        # A business-scoped user id looks like "IN.1234..." and goes in "recipient" instead of "to".
        address = {"recipient": to} if "." in to else {"to": to}
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", **address,
                "type": "text", "text": {"body": text}}
        try:
            response = await self._client.post(f"/{self.phone_number_id}/messages", json=body)
        except httpx.TransportError as exc:
            raise RetryableAdapterError(f"Could not reach Meta: {type(exc).__name__}") from exc

        if response.is_success:
            return response.json()["messages"][0]["id"]
        try:
            error = response.json()["error"]
            code, detail = error.get("code"), error.get("message", "")
        except (ValueError, KeyError, TypeError, AttributeError):
            code, detail = None, response.text[:300]
        message = f"Meta returned {response.status_code} (code {code}): {detail}"
        # 401 is usually an expired token: keep the message so it goes out once the token is fixed.
        if response.status_code in (401, 429) or response.status_code >= 500 or code in RATE_LIMIT_CODES:
            raise RetryableAdapterError(message)
        raise AdapterError(message)
