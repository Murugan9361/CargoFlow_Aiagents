"""Writes one email for one prospect, and enforces the rules that must not depend on the prompt.

With an LLM key configured on the agent (Settings tab) the agent's model writes it; without one a
template writes it from the stored prospect data. Either way the result is only a draft.
"""

import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cargoflow_shared.llm import LLMError
from pydantic import BaseModel, Field

from app import models as m

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"

_PRICE = re.compile(
    r"₹|\$|€|\b(?:rs\.?|inr|usd|rupees?)\s*\d|\d\s*(?:rupees?|inr|usd)\b"
    r"|\bper[- ](?:user|seat|kg|shipment)\b|\d+\s*%\s*(?:off|discount|cheaper|savings?)",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}|\[[^\]\n]{1,60}\]|<[A-Za-z_ ]{2,40}>")


class DraftEmail(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)


class InvalidDraft(ValueError):
    pass


def check_text(subject: str, body: str) -> list[str]:
    problems = []
    if "\n" in subject or "\r" in subject:
        problems.append("the subject must be a single line")
    if not subject.strip() or not body.strip():
        problems.append("subject and body must not be empty")
    both = f"{subject}\n{body}"
    if _PRICE.search(both):
        problems.append("it mentions a price or discount, which outreach emails must not quote")
    if _PLACEHOLDER.search(both):
        problems.append("it contains an unfilled placeholder")
    return problems


def check(email: DraftEmail) -> DraftEmail:
    if problems := check_text(email.subject, email.body):
        raise InvalidDraft("; ".join(problems))
    return email


def value_proposition() -> tuple[str, dict[str, str]]:
    """(one line, {sector: question}) from prompts/value_proposition.md."""
    text = (PROMPTS / "value_proposition.md").read_text(encoding="utf-8")
    line = ""
    questions: dict[str, str] = {}
    section = ""
    for raw in text.splitlines():
        row = raw.strip()
        if row.startswith("## "):
            section = row.lower()
            continue
        if not row or row.startswith("#"):
            continue
        if section.startswith("## one line") and not line:
            line = row
        elif section.startswith("## questions") and row.startswith("- ") and ":" in row:
            sector, _, question = row[2:].partition(":")
            questions[sector.strip().lower()] = question.strip()
    return line, questions


def context_for(prospect: m.Prospect, kind: str, attempt: int) -> dict[str, Any]:
    """Only what the writer needs. The email address and phone number are not sent to a model."""
    line, questions = value_proposition()
    return {
        "kind": kind,
        "attempt": attempt,
        "company": prospect.company_name,
        "contact_name": prospect.contact_name,
        "contact_role": prospect.contact_role,
        "sector": prospect.sector if prospect.sector != "Unclassified" else None,
        "location": prospect.location,
        "description": prospect.description,
        "research_summary": prospect.research_summary,
        "value_proposition": line,
        "sector_question": questions.get((prospect.sector or "").lower()) or questions.get("default"),
        "history": history_for(prospect) if kind == "manual" else None,
    }


def history_for(prospect: m.Prospect) -> dict[str, Any]:
    """What already happened with this prospect, so a new email builds on it instead of repeating it."""
    sent = sorted((e for e in prospect.emails if e.sent_at), key=lambda e: e.sent_at)
    last = sent[-1] if sent else None
    reply = prospect.responses[-1] if prospect.responses else None
    return {
        "emails_sent": len(sent),
        "last_email_subject": last.subject if last else None,
        # Written the way a person would in an email: "19 December 2026".
        "last_email_date": f"{last.sent_at.day} {last.sent_at:%B %Y}" if last else None,
        "replied": reply is not None,
        "last_reply_classification": reply.classification if reply else None,
        "last_reply_text": reply.text[:600] if reply else None,
        "current_status": prospect.response_status,
    }


def template_email(ctx: dict[str, Any]) -> DraftEmail:
    first = (ctx.get("contact_name") or "").split()
    hello = f"Hello {first[0]}," if first else "Hello,"
    company = ctx["company"]
    where = f" in {ctx['location']}" if ctx.get("location") else ""
    sector = f" in the {ctx['sector'].lower()} sector" if ctx.get("sector") else ""
    question = ctx.get("sector_question") or "How does your team handle cargo and freight movement today?"
    value = ctx.get("value_proposition") or "CargoFlow is a cargo and freight company in India."

    if ctx["kind"] == "manual":
        subject, lines = _manual(ctx, hello, company, value, question)
    elif ctx["kind"] == "follow_up":
        subject = f"Following up, as you asked: {company}"
        lines = [
            hello,
            "",
            f"You asked us to get back in touch around now, so I am following up on my earlier note about {company}.",
            "",
            value,
            "",
            f"{question} If it is a good time, a short reply is enough and we will set up a brief call.",
        ]
    elif ctx["kind"] == "reengagement":
        subject = f"Checking in: {company} and CargoFlow"
        lines = [
            hello,
            "",
            f"I wrote to you a while ago about {company} and wanted to check in once more.",
            "",
            value,
            "",
            "If cargo and freight support is something you are looking at, a one-line reply is enough. "
            "If not, no problem at all.",
        ]
    else:
        subject = f"{company}: cargo and freight support"
        lines = [
            hello,
            "",
            f"I am reaching out from CargoFlow about {company}{where}, as a business{sector}.",
            "",
            value,
            "",
            question,
            "",
            "Would a short call next week be useful? A reply to this email is enough.",
        ]
    lines += ["", "Best regards,", "Team CargoFlow"]
    return check(DraftEmail(subject=subject[:200], body="\n".join(lines)))


def _manual(ctx: dict[str, Any], hello: str, company: str, value: str, question: str) -> tuple[str, list[str]]:
    """A new email asked for in the chat. It refers to what really happened and never repeats an earlier email."""
    h = ctx.get("history") or {}
    when = h.get("last_email_date")
    earlier = f" on {when}" if when else ""
    if h.get("last_reply_classification") == "interested":
        return f"Next steps for {company} and CargoFlow", [
            hello, "",
            f"Thank you again for your reply about {company}. A colleague from our sales team will be in touch "
            "to take this forward.", "",
            "In the meantime, it would help to know which routes or shipments matter most to you right now.",
        ]  # fmt: skip
    if h.get("last_reply_classification") == "follow_up_later":
        return f"Following up with {company}", [
            hello, "",
            f"You mentioned it would be better to talk a little later, so I am getting back in touch about {company}.",
            "", value, "",
            f"{question} If now is a better time, a short reply is enough.",
        ]  # fmt: skip
    if h.get("emails_sent"):
        return f"A quick follow-up for {company}", [
            hello, "",
            f"I wrote to you{earlier} about cargo and freight support for {company} and wanted to follow up once.",
            "", value, "",
            "If this is relevant, a one-line reply is enough and we can set up a short call. If not, no problem.",
        ]  # fmt: skip
    return f"{company}: cargo and freight support", [
        hello, "", f"I am reaching out from CargoFlow about {company}.", "", value, "", question, "",
        "Would a short call next week be useful? A reply to this email is enough.",
    ]  # fmt: skip


@dataclass
class Written:
    email: DraftEmail
    by: str  # template | <provider name>


ProviderFactory = Callable[[], Awaitable[Any]]


def _draft_tokens() -> int:
    """One short email is a few hundred tokens. A larger limit raises the cost a provider estimates per request."""
    try:
        return max(100, int(os.environ.get("OUTREACH_DRAFT_MAX_TOKENS", "600")))
    except ValueError:
        return 600


class Writer:
    """provider_factory returns the agent's LLM provider (the kit decides mock or live from the key store)."""

    def __init__(self, provider_factory: ProviderFactory | None = None) -> None:
        self._factory = provider_factory

    async def write(self, prospect: m.Prospect, kind: str = "initial", attempt: int = 1) -> Written:
        ctx = context_for(prospect, kind, attempt)
        try:
            provider = await self._factory() if self._factory else None
        except Exception:  # noqa: BLE001 - no key (or no provider): the template writes, the chat says why
            provider = None
        if provider is None or getattr(provider, "is_mock", True):
            return Written(template_email(ctx), "template")
        system = (PROMPTS / "system.md").read_text(encoding="utf-8")
        user = json.dumps(ctx, ensure_ascii=False)
        feedback = ""
        for _ in range(2):
            try:
                result = await provider.complete(
                    system=system,
                    messages=[{"role": "user", "content": user + feedback}],
                    schema=DraftEmail,
                    max_tokens=_draft_tokens(),
                )
                return Written(check(result.parsed), str(provider.name)[:32])
            except (LLMError, InvalidDraft) as exc:
                feedback = f"\n\nYour previous draft was refused: {exc}. Write it again and fix this."
        # The model failed twice: the template still gives the prospect a draft a person can review.
        return Written(template_email(ctx), "template:model_failed")
