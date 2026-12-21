"""The Business Profile: the one place where an industry lives.

Every agent builds its prompt from its own role + the active profile + its knowledge base, so no
industry words belong in code or in the role prompts. Profiles are JSON files in shared/profiles/.
The active one is chosen by the ACTIVE_PROFILE setting (an id such as "sample_software").
"""

import json
import os
import re
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .paths import shared_file

DEFAULT_PROFILE_ID = "sample_software"
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class Company(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    tagline: str = ""
    sells: str = Field(min_length=1, description="What the company sells, in one or two sentences.")
    icp: str = Field(min_length=1, description="Target customer description.")
    regions: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=lambda: ["English"])


class Factor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1)
    weight: int = Field(ge=0, le=100)
    hint: str = ""


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hand_over: int = Field(default=70, ge=1, le=100)
    nurture: int = Field(default=40, ge=0, le=99)

    @model_validator(mode="after")
    def _ordered(self) -> "Thresholds":
        if self.nurture >= self.hand_over:
            raise ValueError("nurture threshold must be lower than the hand-over threshold")
        return self


class BusinessHours(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tz: str = "Asia/Kolkata"
    days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])  # 1 = Monday
    start: str = Field(default="10:00", pattern=r"^\d{2}:\d{2}$")
    end: str = Field(default="19:00", pattern=r"^\d{2}:\d{2}$")


class OwnerRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    when: str = Field(min_length=1, description="A plain condition such as: region is Chennai")
    owner: str = ""


class Compliance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    india: bool = True  # DND, 140-series for cold calls, opt-in, 72-hour WhatsApp window, DPDP


DEFAULT_FACTORS = [
    Factor(key="business_fit", label="Business fit", weight=25, hint="Does the company match the target customer?"),
    Factor(key="contact_role", label="Contact role", weight=15, hint="Is the contact a decision maker or influencer?"),
    Factor(key="company_size", label="Company size", weight=15, hint="Is the size in the range we serve?"),
    Factor(key="pain_need", label="Pain / need", weight=20, hint="Did they describe a problem we solve?"),
    Factor(key="timeline", label="Timeline", weight=15, hint="Do they plan to act soon?"),
    Factor(key="budget_fit", label="Budget fit", weight=10, hint="Does their budget signal fit? Never ask for a number."),
]


class BusinessProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1)
    company: Company
    knowledge_files: list[str] = Field(default_factory=list)
    pricing_mode: Literal["handoff_only"] = "handoff_only"
    scorecard: list[Factor] = Field(default_factory=lambda: [f.model_copy() for f in DEFAULT_FACTORS])
    thresholds: Thresholds = Field(default_factory=Thresholds)
    business_hours: BusinessHours = Field(default_factory=BusinessHours)
    owner_rules: list[OwnerRule] = Field(default_factory=list)
    compliance: Compliance = Field(default_factory=Compliance)
    sample_leads: list[dict] = Field(default_factory=list)

    @field_validator("scorecard")
    @classmethod
    def _weights_total_100(cls, factors: list[Factor]) -> list[Factor]:
        if not factors:
            raise ValueError("the scorecard needs at least one factor")
        keys = [f.key for f in factors]
        if len(set(keys)) != len(keys):
            raise ValueError("scorecard factor keys must be unique")
        total = sum(f.weight for f in factors)
        if total != 100:
            raise ValueError(f"scorecard weights must add up to 100, they add up to {total}")
        return factors

    # -- prompt support -------------------------------------------------------------------------

    def values(self) -> dict[str, str]:
        c = self.company
        return {
            "company_name": c.name,
            "company_tagline": c.tagline,
            "company_sells": c.sells,
            "customer": c.icp,
            "regions": ", ".join(c.regions) or "not set",
            "languages": " or ".join(c.languages) or "English",
            "hand_over_score": str(self.thresholds.hand_over),
            "nurture_score": str(self.thresholds.nurture),
            "profile_name": self.name,
        }

    def fill(self, text: str) -> str:
        """Replaces {{company_name}} style placeholders. Unknown ones are left alone."""
        values = self.values()
        return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)

    def prompt_section(self) -> str:
        c, t, h = self.company, self.thresholds, self.business_hours
        factors = "\n".join(
            f"  - {f.label} (`{f.key}`, max {f.weight})" + (f": {f.hint}" if f.hint else "")
            for f in self.scorecard
        )
        days = ", ".join("Mon Tue Wed Thu Fri Sat Sun".split()[d - 1] for d in h.days if 1 <= d <= 7)
        lines = [
            f"- Company: {c.name}" + (f" ({c.tagline})" if c.tagline else ""),
            f"- What it sells: {c.sells}",
            f"- Target customer: {c.icp}",
            f"- Regions: {', '.join(c.regions) or 'not set'}",
            f"- Languages: {', '.join(c.languages)}",
            f"- Pricing mode: {self.pricing_mode} (never quote a price; hand over)",
            f"- Scorecard (total 100):\n{factors}",
            f"- Thresholds: {t.hand_over}+ goes to a salesperson; {t.nurture} to {t.hand_over - 1} is nurtured; "
            f"below {t.nurture} is a slow, low-frequency track",
            f"- Business hours: {days} {h.start} to {h.end} ({h.tz})",
        ]
        if self.owner_rules:
            lines.append("- Owner rules:\n" + "\n".join(f"  - {r.when} -> {r.owner or 'unassigned'}" for r in self.owner_rules))
        lines.append(f"- India compliance: {'on' if self.compliance.india else 'off'}")
        return (
            f"## Business profile: {self.name}\n"
            "This is the business you work for. Talk only about it. If something is outside it and outside "
            "what the owner asked for in this chat, refuse politely and offer a human.\n" + "\n".join(lines)
        )


def profiles_dir():
    return shared_file("profiles")


def list_profiles() -> list[str]:
    root = profiles_dir()
    return sorted(p.stem for p in root.glob("*.json")) if root.is_dir() else []


def load_profile(profile_id: str) -> BusinessProfile:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", profile_id or ""):
        raise ValueError(f"bad profile id {profile_id!r}")
    path = profiles_dir() / f"{profile_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"profile {profile_id!r} not found in shared/profiles/")
    return BusinessProfile.model_validate(json.loads(path.read_text("utf-8")))


def active_profile_id() -> str:
    return os.environ.get("ACTIVE_PROFILE") or DEFAULT_PROFILE_ID


@lru_cache(maxsize=8)
def _cached(profile_id: str) -> BusinessProfile:
    return load_profile(profile_id)


def active_profile() -> BusinessProfile:
    return _cached(active_profile_id())


def clear_cache() -> None:
    _cached.cache_clear()
