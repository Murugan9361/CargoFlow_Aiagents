"""Buying signals, the Claude fit check, and the rules that pick a result status."""
import json
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict

from cargoflow_shared.llm import ClaudeClient, LLMClient, get_llm_client

from app.adapters import Contact, Enrichment
from app.config import ICP

BusinessType = Literal["Forwarder", "CHA", "NVOCC", "3PL", "Courier"]
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "system.md"
FIELDS = ("city", "branches", "staff_size", "business_type", "website")
T = TypeVar("T", bound=BaseModel)

# Free mailbox providers. A verified address here is a person's own email, not a business one.
PERSONAL_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com",
    "yahoo.com", "yahoo.in", "yahoo.co.in", "ymail.com", "rocketmail.com",
    "hotmail.com", "outlook.com", "outlook.in", "live.com", "live.in", "msn.com",
    "icloud.com", "me.com", "mac.com",
    "rediffmail.com", "rediff.com",
    "protonmail.com", "proton.me", "pm.me",
    "aol.com", "gmx.com", "mail.com", "yandex.com", "zohomail.com", "zohomail.in",
})


def is_business_email(address: str | None) -> bool:
    local, _, domain = (address or "").strip().rpartition("@")
    domain = domain.casefold().rstrip(".")
    return bool(local) and "." in domain and domain not in PERSONAL_EMAIL_DOMAINS


class Status(StrEnum):
    ENRICHED = "Enriched"
    NO_PHONE = "No phone found"
    NO_DECISION_MAKER = "No decision maker"
    DUPLICATE = "Duplicate"
    OUT_OF_PROFILE = "Out of profile"


class FitResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fit: bool
    business_type: BusinessType | None = None
    reasons: list[str] = []
    signals: list[str] = []
    missing: list[str] = []


def detect_signals(e: Enrichment) -> list[tuple[str, str]]:
    """(kind, evidence) pairs. Evidence is always text the provider returned."""
    found: list[tuple[str, str]] = []
    for post in e.job_posts:
        found.append(("hiring", post))
        lowered = post.lower()
        if "excel" in lowered or "tally" in lowered:
            found.append(("excel_or_tally", post))
    for item in e.news:
        lowered = item.lower()
        if "branch" in lowered:
            found.append(("new_branch", item))
        if "trade lane" in lowered:
            found.append(("new_trade_lane", item))
    return found


def outside_hard_rules(e: Enrichment, icp: ICP) -> list[str]:
    """Reasons a company is out of profile on known facts alone. A missing value is not a reason."""
    reasons = []
    if e.city and e.city.casefold() not in {c.casefold() for c in icp.cities}:
        reasons.append(f"city {e.city} is not in the profile")
    if e.staff_size is not None and not icp.staff_min <= e.staff_size <= icp.staff_max:
        reasons.append(f"staff size {e.staff_size} is outside {icp.staff_min} to {icp.staff_max}")
    if e.business_type and e.business_type not in icp.business_types:
        reasons.append(f"business type {e.business_type} is not in the profile")
    return reasons


class RuleBasedMockLLM:
    """LLM_MODE=mock: answers the fit check from the same facts, with no network."""

    def __init__(self, icp: ICP) -> None:
        self.icp = icp

    async def complete_json(self, *, system: str, user: str, schema: type[T]) -> T:
        company = json.loads(user)["company"]
        e = Enrichment(**{k: company.get(k) for k in FIELDS})
        reasons = outside_hard_rules(e, self.icp)
        return schema.model_validate(
            {
                "fit": not reasons,
                "business_type": e.business_type if e.business_type in self.icp.business_types else None,
                "reasons": reasons or ["matches the profile on the known fields"],
            }
        )


def make_llm(icp: ICP) -> LLMClient:
    client = get_llm_client()
    return client if isinstance(client, ClaudeClient) else RuleBasedMockLLM(icp)


async def check_fit(
    llm: LLMClient, icp: ICP, name: str, e: Enrichment, signals: list[tuple[str, str]]
) -> FitResult:
    company = {"name": name, **asdict(e)}
    user = json.dumps(
        {"profile": icp.model_dump(), "company": company, "detected_signals": signals}, ensure_ascii=False
    )
    result = await llm.complete_json(system=PROMPT_PATH.read_text(encoding="utf-8"), user=user, schema=FitResult)
    # The model may not add facts: signals and missing fields are computed here, not taken from it.
    return result.model_copy(
        update={
            "signals": sorted({kind for kind, _ in signals}),
            "missing": [f for f in FIELDS if company[f] in (None, "")],
        }
    )


def decide_status(
    fit: FitResult | None,
    hard_reasons: list[str],
    contacts: list[Contact],
    *,
    require_verified_phone: bool = True,
) -> Status:
    """Duplicates never reach this. Order: profile first, then decision maker, then phone."""
    if hard_reasons or fit is None or not fit.fit:
        return Status.OUT_OF_PROFILE
    if not contacts:
        return Status.NO_DECISION_MAKER
    has_phone = any(c.phone and c.phone_verified for c in contacts)
    has_email = any(c.email_verified and is_business_email(c.email) for c in contacts)
    if has_phone or (has_email and not require_verified_phone):
        return Status.ENRICHED
    return Status.NO_PHONE
