from typing import Literal

from pydantic import BaseModel

from cargoflow_shared.schemas.lead import LeadPayload, LeadSource


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: str
    checks: dict[str, bool]


__all__ = ["HealthResponse", "LeadPayload", "LeadSource", "ReadyResponse"]
