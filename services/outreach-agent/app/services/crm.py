"""First emails for the CRM pipeline (colleges, schools, IT companies), and the checks that decide approval.

Claude writes each email from the lead's own fields and the sector profile (prompts/sector_profiles.json).
Without an LLM key a template writes it from the same inputs. Either way the server checks the result:
80-120 words, subject under 8 words, no price, no placeholder, no number that is not in the inputs, and the
four closing lines at the end. A draft that fails a check is saved as needs_review and cannot be approved.
"""

import json
import re
from functools import cache
from typing import Any, Literal

from cargoflow_shared.db import utcnow
from cargoflow_shared.llm import LLMError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import models as m
from app.config import Settings
from app.models import EmailStatus as E
from app.services import drafting, emails
from app.services.common import Conflict, NotFound, get_email, log

CLOSING_LINES = (
    "Share your phone number for any queries, and let us know if WhatsApp is fine for you.",
    "If you'd rather not hear from us, just reply 'stop' and we won't email again.",
    "Regards,",
    "Team CargoFlow",
)
OPT_OUT_LINE = CLOSING_LINES[1]
MIN_WORDS, MAX_WORDS, MAX_SUBJECT_WORDS = 80, 120, 7
SECTORS = ("College", "School", "IT")
FACT_FIELDS = ("name", "designation", "organisation", "city", "sector")
# Statuses in which "Draft all emails" may (re)write the initial email.
REWRITABLE = (E.DRAFT, E.PENDING_APPROVAL, E.REJECTED)

_SCHOOL = re.compile(r"\b(school|matric\w*|vidyalaya|vidya mandir|academy|cbse|icse|kindergarten)\b", re.I)
_COLLEGE = re.compile(r"\b(college|university|institute|polytechnic|engineering|arts and science)\b", re.I)
_IT_SECTOR = re.compile(r"\b(it|it services|technology|software|saas|tech|information technology)\b", re.I)
# Only used when the source gives no sector: names that clearly say IT.
_IT_NAME = re.compile(r"\b(infotech|software|technologies|tech labs|it services|it solutions)\b", re.I)
_DIGITS = re.compile(r"\d+")


def sector_of(prospect: m.Prospect) -> str:
    """College, School, IT or Other. The stored sector decides; the name is used only when there is none."""
    given = (prospect.sector or "").strip()
    if given and given != "Unclassified":
        for sector, pattern in (("School", _SCHOOL), ("College", _COLLEGE), ("IT", _IT_SECTOR)):
            if pattern.search(given):
                return sector
        return "Other"
    name = prospect.company_name or ""
    for sector, pattern in (("School", _SCHOOL), ("College", _COLLEGE), ("IT", _IT_NAME)):
        if pattern.search(name):
            return sector
    return "Other"


@cache
def profiles() -> dict[str, dict[str, Any]]:
    data = json.loads((drafting.PROMPTS / "sector_profiles.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def profile_for(sector: str) -> dict[str, Any]:
    return profiles().get(sector) or profiles()["Other"]


def lead_facts(prospect: m.Prospect) -> dict[str, Any]:
    """The only facts a draft may use. Email address and phone number never go to a model."""
    return {
        "id": prospect.id,
        "name": prospect.contact_name,
        "designation": prospect.contact_role,
        "organisation": prospect.company_name,
        "city": prospect.location,
        "sector": sector_of(prospect),
    }


# ---- checks ----------------------------------------------------------------------------------------


def word_count(body: str) -> int:
    return len(re.findall(r"\S+", body))


def _lines(body: str) -> list[str]:
    return [line.strip() for line in body.replace("\r\n", "\n").split("\n") if line.strip()]


def ends_with_closing(body: str) -> bool:
    return tuple(_lines(body)[-len(CLOSING_LINES) :]) == CLOSING_LINES


def check(subject: str, body: str, prospect: m.Prospect | None = None) -> list[str]:
    """Every reason this text must not be approved. Empty list = it passes."""
    problems = drafting.check_text(subject, body)
    words = word_count(body)
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"the body has {words} words; it must have {MIN_WORDS} to {MAX_WORDS}")
    if len(subject.split()) > MAX_SUBJECT_WORDS:
        problems.append("the subject must be under 8 words")
    if not ends_with_closing(body):
        problems.append("the body must end with the four closing lines, unchanged")
    if prospect is not None:
        allowed = " ".join(str(v) for v in lead_facts(prospect).values() if v)
        allowed += " " + json.dumps(profile_for(sector_of(prospect)))
        known = set(_DIGITS.findall(allowed))
        if invented := sorted(set(_DIGITS.findall(body)) - known):
            problems.append(f"it mentions numbers that are not in the lead data ({', '.join(invented)})")
    return problems


def _level(facts: dict[str, Any]) -> str:
    present = sum(1 for k in ("name", "designation", "city") if facts.get(k))
    return {3: "High", 2: "Medium"}.get(present, "Low")


def meta_for(
    prospect: m.Prospect,
    subject: str,
    body: str,
    *,
    writer: str,
    level: str,
    facts_used: list[str],
    model_status: str = "ok",
    review_note: str | None = None,
) -> dict[str, Any]:
    problems = check(subject, body, prospect)
    notes = [n for n in (review_note, *problems) if n]
    return {
        "writer": writer,
        "personalization_level": level,
        "facts_used": [f for f in facts_used if f in FACT_FIELDS],
        "check": "needs_review" if problems or model_status != "ok" else "ok",
        "problems": problems,
        "review_note": "; ".join(notes)[:500] or None,
        "word_count": word_count(body),
        "checked_at": utcnow().isoformat(),
    }


# ---- writing ---------------------------------------------------------------------------------------


class CrmDraftOut(BaseModel):
    """What Claude returns for one lead."""

    lead_id: int
    status: Literal["ok", "needs_review"]
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=3000)
    personalization_level: Literal["High", "Medium", "Low"]
    facts_used: list[str] = Field(default_factory=list)
    word_count: int = 0
    review_note: str | None = None


class Draft(BaseModel):
    subject: str
    body: str
    meta: dict[str, Any]
    by: str


def template(prospect: m.Prospect) -> Draft:
    """Written from the lead's fields and the sector profile only."""
    facts = lead_facts(prospect)
    profile = profile_for(facts["sector"])
    name, role, org, city = facts["name"], facts["designation"], facts["organisation"], facts["city"]
    greeting = f"Dear {name}," if name else "Dear Sir or Madam,"
    where = f" in {city}" if city else ""
    if role:
        opening = f"As {role} at {org}{where}, you see how every enquiry that reaches your team is handled."
    else:
        opening = f"I am writing to the team at {org}{where} about how enquiries are followed up."
    body = "\n\n".join(
        [
            greeting,
            opening,
            f"{profile['problem']} {profile['offer']}",
            profile["ask"],
            "\n".join(CLOSING_LINES),
        ]
    )
    subject = profile["subject"].format(organisation=org)
    if len(subject.split()) > MAX_SUBJECT_WORDS:
        subject = f"Enquiries at {org}"
    used = [k for k in ("name", "designation", "organisation", "city") if facts.get(k)]
    missing = [
        label for key, label in (("name", "name"), ("designation", "designation")) if not facts.get(key)
    ]
    note = (
        f"No {' or '.join(missing)} in the lead data. Confirm the greeting before approving."
        if missing
        else None
    )
    meta = meta_for(
        prospect,
        subject,
        body,
        writer="template",
        level=_level(facts),
        facts_used=used,
        model_status="needs_review" if missing else "ok",
        review_note=note,
    )
    return Draft(subject=subject, body=body, meta=meta, by="template")


async def write(prospect: m.Prospect, provider: Any | None) -> Draft:
    """Claude when a live provider is configured else the template."""
    if provider is None or getattr(provider, "is_mock", True):
        return template(prospect)
    system = (drafting.PROMPTS / "crm_draft.md").read_text(encoding="utf-8")
    facts = lead_facts(prospect)
    user = json.dumps(
        {"lead": facts, "sector_profile": profile_for(facts["sector"]), "closing_lines": list(CLOSING_LINES)},
        ensure_ascii=False,
    )
    feedback = ""
    last: CrmDraftOut | None = None
    for _ in range(2):
        try:
            result = await provider.complete(
                system=system,
                messages=[{"role": "user", "content": user + feedback}],
                schema=CrmDraftOut,
                max_tokens=1200,
            )
        except LLMError as exc:
            feedback = (
                f"\n\nYour previous answer could not be used ({type(exc).__name__}). Return valid JSON."
            )
            continue
        last = result.parsed
        problems = check(last.subject, last.body, prospect)
        if not problems:
            break
        feedback = "\n\nYour previous draft failed these checks: " + "; ".join(problems) + ". Write it again."
    if last is None:
        draft = template(prospect)
        draft.meta["review_note"] = "; ".join(
            x for x in ("Claude was unavailable; written from the template.", draft.meta["review_note"]) if x
        )
        return draft
    meta = meta_for(
        prospect,
        last.subject.strip(),
        last.body.strip(),
        writer="claude",
        level=last.personalization_level,
        facts_used=last.facts_used,
        model_status=last.status,
        review_note=last.review_note,
    )
    return Draft(subject=last.subject.strip(), body=last.body.strip(), meta=meta, by=str(provider.name)[:32])


def save(session: Session, prospect: m.Prospect, draft: Draft, actor: str) -> m.Email:
    """Stores the draft as the prospect's initial email: a new one, or a rewrite of an unsent one."""
    email = emails.initial_email(prospect)
    if email is None:
        written = drafting.Written(drafting.DraftEmail(subject=draft.subject, body=draft.body), draft.by)
        email = emails.add_draft(session, prospect, written, actor=actor)
    elif email.status in REWRITABLE:
        email.generated_subject, email.generated_body, email.generated_by = (
            draft.subject,
            draft.body,
            draft.by,
        )
        email.subject, email.body, email.edited = draft.subject, draft.body, False
        email.status, email.approved_by, email.approved_at = E.PENDING_APPROVAL, None, None
        log(session, prospect, actor, "email.redrafted", email_id=email.id, by=draft.by)
    else:
        raise Conflict(f"The initial email is already {email.status}; it is not rewritten")
    email.meta = draft.meta
    return email


# ---- review -----------------------------------------------------------------------------------------


def initial(session: Session, email_id: int, lock: bool = True) -> m.Email:
    email = get_email(session, email_id, lock=lock)
    if email.kind != m.EmailKind.INITIAL:
        raise NotFound("Draft not found")
    return email


def edit(session: Session, email_id: int, subject: str, body: str, actor: str) -> m.Email:
    """Saves a reviewer's edit and checks it again. A failing edit is saved, marked needs_review."""
    email = initial(session, email_id)
    if email.status not in (*emails.EDITABLE, E.REJECTED):
        raise Conflict(f"This email is {email.status} and can no longer be edited")
    subject, body = subject.strip(), body.strip()
    if not subject or not body or "\n" in subject:
        raise drafting.InvalidDraft("subject and body must not be empty, and the subject must be one line")
    changed = (subject, body) != (email.subject, email.body)
    email.subject, email.body, email.edited = subject, body, email.edited or changed
    if changed and email.status in (E.APPROVED, E.REJECTED):
        email.status, email.approved_at, email.approved_by = E.PENDING_APPROVAL, None, None
    old = email.meta or {}
    email.meta = meta_for(
        email.prospect,
        subject,
        body,
        writer=old.get("writer", "person"),
        level=old.get("personalization_level", "Low"),
        facts_used=old.get("facts_used", []),
        review_note=None,
    )
    email.meta["edited_by"] = actor
    log(
        session,
        email.prospect,
        actor,
        "email.edited",
        email_id=email.id,
        changed=changed,
        check=email.meta["check"],
        problems=email.meta["problems"],
    )
    return email


def approve(session: Session, email_id: int, actor: str, settings: Settings) -> m.Email:
    """Queues the draft for the paced sender. Refused while the server check fails."""
    email = initial(session, email_id)
    if problems := check(email.subject, email.body, email.prospect):
        raise drafting.InvalidDraft("Cannot approve: " + "; ".join(problems))
    emails.approve(session, email_id, actor, settings)
    email.meta = {**(email.meta or {}), "problems": [], "approved_after_check": utcnow().isoformat()}
    return email


def reject(session: Session, email_id: int, actor: str, reason: str | None) -> m.Email:
    initial(session, email_id)
    return emails.reject(session, email_id, actor, reason)
