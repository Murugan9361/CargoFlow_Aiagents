"""Settings come from the environment."""
import os
from dataclasses import dataclass

SERVICE_NAME = "whatsapp-agent"


@dataclass(frozen=True)
class Settings:
    provider: str
    redis_url: str | None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            provider=os.environ.get("WHATSAPP_PROVIDER") or "mock",
            redis_url=os.environ.get("REDIS_URL") or None,
        )
