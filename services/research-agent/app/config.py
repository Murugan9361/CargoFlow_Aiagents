"""Settings come from the environment. infra/docker-compose.yml injects them."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

SERVICE_NAME = "research-agent"
ICP_PATH = Path(__file__).with_name("icp.json")


class ICP(BaseModel):
    business_types: list[str]
    staff_min: int
    staff_max: int
    cities: list[str]


def load_icp() -> ICP:
    return ICP.model_validate(json.loads(ICP_PATH.read_text(encoding="utf-8")))


def _optional_int(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


@dataclass(frozen=True)
class Settings:
    adapter_mode: str
    redis_url: str | None
    weekly_hour_ist: int
    budgets: dict[str, int | None]
    # Credits charged per call, keyed by provider then operation. Only used by the real adapters.
    costs: dict[str, dict[str, int | None]]

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("RESEARCH_ADAPTER_MODE") or "mock"
        if mode not in ("mock", "live"):
            raise ValueError(f"RESEARCH_ADAPTER_MODE must be 'mock' or 'live', got {mode!r}")
        providers = {"apollo": "APOLLO", "vibe": "VIBE"}
        return cls(
            adapter_mode=mode,
            redis_url=os.environ.get("REDIS_URL") or None,
            weekly_hour_ist=int(os.environ.get("RESEARCH_WEEKLY_HOUR_IST") or 9),
            budgets={p: _optional_int(f"{e}_CREDIT_BUDGET") for p, e in providers.items()},
            costs={
                p: {op: _optional_int(f"{e}_COST_{op.upper()}") for op in ("search", "enrich", "contacts")}
                for p, e in providers.items()
            },
        )
