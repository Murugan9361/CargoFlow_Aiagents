from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings

SERVICE_NAME = "gateway"

PREFIXES = {
    "research": 8001,
    "ad": 8002,
    "outreach": 8003,
    "whatsapp": 8004,
    "calling": 8005,
    "qualifier": 8006,
    "handoff": 8007,
    "nurture": 8008,
    "closing": 8009,
    "analytics": 8010,
}


class Settings(BaseSettings):
    jwt_secret: SecretStr = Field(min_length=32)
    admin_email: str
    admin_password: SecretStr = Field(min_length=12)
    jwt_ttl_minutes: int = 60
    company_id: str = "default"
    approver_email: str = ""  # optional second sign-in, for ads that need two approvers
    approver_password: SecretStr = SecretStr("")
    redis_url: str = "redis://redis:6379/0"
    cors_origins: str = "http://localhost:5173"
    rate_limit_per_minute: int = 120
    login_rate_limit_per_minute: int = 10

    def service_urls(self) -> dict[str, str]:
        return {p: f"http://{p}-agent:{port}" for p, port in PREFIXES.items()}
