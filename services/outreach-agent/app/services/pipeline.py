"""Read views for the 11-tab Outreach page, CSV parsing and the suppression list.

Every view is computed from stored rows. Nothing here sends, approves or classifies: it only reports.
"""

import csv
import io
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from cargoflow_shared.db import utcnow
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models as m
from app.config import Settings
from app.models import EmailStatus as E
from app.services import crm, handoffs, inbox, intake, responses, sending
from app.services.common import email_hash, normalize_phone, runtime_settings

IST = timezone(timedelta(hours=5, minutes=30), "IST")
SENT_EVENTS = ("simulated", "smtp_accepted")
WAITING = (E.APPROVED, E.SENDING)


def _iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=UTC).isoformat() if value else None


def load_prospects(session: Session) -> list[m.Prospect]:
    query = (
        select(m.Prospect)
        .options(
            selectinload(m.Prospect.emails).selectinload(m.Email.events),
            selectinload(m.Prospect.responses),
            selectinload(m.Prospect.handoffs),
        )
        .order_by(m.Prospect.id)
    )
    return list(session.scalars(query))


def _suppressed_since(session: Session) -> dict[str, datetime]:
    rows = session.execute(
        select(m.Unsubscribe.hash, m.Unsubscribe.recorded_at).where(m.Unsubscribe.revoked_at.is_(None))
    ).all()
    out: dict[str, datetime] = {}
    for h, at in rows:
        out[h] = min(out.get(h, at), at)
    return out


def _events(p: m.Prospect) -> list[m.EmailEvent]:
    return [ev for e in p.emails for ev in e.events]


def _detail(ev: m.EmailEvent) -> dict[str, Any]:
    try:
        data = json.loads(ev.detail or "{}")
        return data if isinstance(data, dict) else {"text": str(data)}
    except ValueError:
        return {"text": ev.detail}


def outcome(p: m.Prospect) -> str:
    types = {ev.type for ev in _events(p)}
    if any(e.status == E.BOUNCED for e in p.emails) or "soft_bounce" in types:
        return "bounced"
    if p.responses or "clicked" in types:
        return "viewed"
    if any(e.sent_at for e in p.emails):
        return "no_reply"
    return "not_sent"


def customer(p: m.Prospect) -> str | None:
    """Interested / Little ok / Not interested, from the latest reply. A click without a reply is Little ok."""
    if p.responses:
        return inbox.customer_status(p.responses[-1].classification)
    if any(ev.type == "clicked" for ev in _events(p)):
        return "Little ok"
    return None


def upset(p: m.Prospect) -> bool:
    return bool(p.responses) and p.responses[-1].classification == m.ResponseStatus.UPSET


def _routed_by_person(p: m.Prospect) -> str | None:
    """The target a person chose most recently (a tab or the chat), if any row still stands."""
    rows = [h for h in p.handoffs if h.requested_by and h.status != "cancelled"]
    return max(rows, key=lambda h: (h.updated_at, h.id)).target if rows else None


def route(p: m.Prospect) -> str | None:
    """handoff | whatsapp | stopped. A person's routing choice wins; otherwise the latest reply or click decides."""
    if chosen := _routed_by_person(p):
        return chosen
    if outcome(p) != "viewed":
        return None
    if upset(p):
        return "handoff"  # stop every automatic message and hand over at once
    return {"Interested": "handoff", "Little ok": "whatsapp"}.get(customer(p) or "", "stopped")


# Which one tab a lead is in. Every lead is in exactly one, so the badges never overlap.
STAGES = ("leads", "drafts", "automation", "no-reply", "bounced", "viewed", "handoff", "whatsapp")


def stage(p: m.Prospect) -> str:
    out, chosen = outcome(p), route(p)
    if chosen in ("handoff", "whatsapp"):
        return chosen
    if out == "bounced":
        return "bounced"
    if out == "viewed":
        return "viewed"
    if out == "no_reply":
        return "no-reply"
    first = next((e for e in p.emails if e.kind == m.EmailKind.INITIAL), None)
    if first is None or first.status == E.CANCELLED:
        return "leads"
    if first.status in (E.DRAFT, E.PENDING_APPROVAL, E.REJECTED):
        return "drafts"
    return "automation"  # approved, sending, failed or uncertain


def intake_check(p: m.Prospect, suppressed: dict[str, datetime]) -> tuple[str, str]:
    """What the server found when the lead came in: Valid, Duplicate, Opted-out or Invalid, with the reason."""
    since = suppressed.get(email_hash(p.email) or "")
    if p.email_permission is False:
        return "Opted-out", "The source says this contact must not be emailed."
    if since is not None and since <= p.created_at + timedelta(seconds=5):
        return "Opted-out", "The address was already on the suppression list."
    if p.intake_status == m.IntakeStatus.DUPLICATE:
        return "Duplicate", f"Same lead as #{p.duplicate_of_id}; this record is kept aside."
    if p.intake_status in (m.IntakeStatus.INCOMPLETE, m.IntakeStatus.FAILED):
        return "Invalid", "; ".join(p.validation_errors) or "Needs review."
    extra = [x for x in p.validation_errors if "kept for review" in x]
    return "Valid", "All required fields present." + (f" Note: {extra[0]}." if extra else "")


def research(p: m.Prospect) -> dict[str, Any]:
    raw = p.raw_research or {}
    if p.lead_source.startswith("research_agent"):
        people = raw.get("decision_makers") or []
        verified = any(d.get("email_verified") and (d.get("email") or "").lower() == p.email for d in people)
        published = intake.published_field(raw, "email")  # a real company: checked against its own website
        if published.get("status") == "verified" and (published.get("value") or "").lower() == p.email:
            verified = True
        return {
            "source": f"Research Agent ({raw.get('source') or p.lead_source.partition(':')[2] or 'unknown'})",
            "verified_email": verified,
            "date_found": raw.get("found_at") or _iso(p.created_at),
        }
    return {
        "source": "CSV upload" if p.lead_source == "csv_upload" else p.lead_source,
        "verified_email": False,
        "date_found": _iso(p.created_at),
    }


def lead_row(p: m.Prospect, suppressed: dict[str, datetime]) -> dict[str, Any]:
    check, note = intake_check(p, suppressed)
    return {
        "id": p.id,
        "name": p.contact_name,
        "designation": p.contact_role,
        "organisation": p.company_name,
        "sector": crm.sector_of(p),
        "city": p.location,
        "email": p.email,
        "phone": p.phone,
        "whatsapp_ok": bool(p.whatsapp_permission),
        "intake": check,
        "intake_note": note,
        "outcome": outcome(p),
        "route": route(p),
        "stage": stage(p),
        "customer": customer(p),
        "upset": upset(p),
        "suppressed": email_hash(p.email) in suppressed if p.email else False,
        "research": research(p),
        "created_at": _iso(p.created_at),
    }


def leads(session: Session) -> list[dict[str, Any]]:
    suppressed = _suppressed_since(session)
    return [lead_row(p, suppressed) for p in load_prospects(session)]


# ---- drafts -----------------------------------------------------------------------------------------


def draft_row(email: m.Email) -> dict[str, Any]:
    meta = email.meta or {}
    problems = crm.check(email.subject, email.body, email.prospect)
    # needs_review when the server check fails now, or when the writer flagged a missing or unclear fact.
    status = "needs_review" if problems or meta.get("check") == "needs_review" else "ok"
    return {
        "id": email.id,
        "lead_id": email.prospect_id,
        "subject": email.subject,
        "body": email.body,
        "words": crm.word_count(email.body),
        "personalization": meta.get("personalization_level") or "Low",
        "status": status,
        "review_note": "; ".join(problems) if problems else meta.get("review_note"),
        "problems": problems,
        "facts_used": meta.get("facts_used") or [],
        "writer": meta.get("writer") or email.generated_by,
        "email_status": email.status,
        "approved_by": email.approved_by,
        "approved_at": _iso(email.approved_at),
        "sent_at": _iso(email.sent_at),
        "edited": email.edited,
    }


def drafts(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(m.Email).where(m.Email.kind == m.EmailKind.INITIAL).order_by(m.Email.prospect_id)
    )
    return [draft_row(e) for e in rows]


# ---- send queue ---------------------------------------------------------------------------------------


def send_queue(session: Session, settings: Settings) -> dict[str, Any]:
    now = utcnow()
    cfg = runtime_settings(session, settings)
    rows = list(
        session.scalars(
            select(m.Email)
            .where(m.Email.status.in_((*WAITING, *m.SENT_EMAIL, E.FAILED, E.UNCERTAIN)))
            .order_by(m.Email.id)
        )
    )
    queued = sorted((e for e in rows if e.status in WAITING), key=lambda e: (e.approved_at or now, e.id))
    gap = (settings.send_gap_min_seconds + settings.send_gap_max_seconds) / 2
    start = max(now, cfg.next_send_at or now)
    items = []
    for i, e in enumerate(queued):
        items.append(
            {
                "email_id": e.id,
                "lead_id": e.prospect_id,
                "mailbox": settings.smtp_from_email,
                "scheduled_at": _iso(start + timedelta(seconds=gap * i)),
                "status": "queued",
                "simulated": settings.sending_mode == "simulation",
                "message_id": None,
                "error": None,
            }
        )
    for e in sorted(
        (e for e in rows if e.status not in WAITING), key=lambda e: e.attempted_at or now, reverse=True
    ):
        failed = e.status in (E.FAILED, E.UNCERTAIN)
        items.append(
            {
                "email_id": e.id,
                "lead_id": e.prospect_id,
                "mailbox": settings.smtp_from_email,
                "scheduled_at": _iso(e.sent_at or e.attempted_at),
                "status": "failed" if failed else "sent",
                "simulated": e.mode == "simulation",
                "message_id": e.smtp_message_id,
                "error": e.error,
            }
        )
    ok, why = sending.queue_state(session, settings, now)
    return {
        "settings": {
            "daily_limit": settings.daily_limit,
            "sent_today": sending.used_today(session, now),
            "gap_min_seconds": settings.send_gap_min_seconds,
            "gap_max_seconds": settings.send_gap_max_seconds,
            "paused": cfg.sending_paused,
            "state": "ready" if ok else why,
            "next_send_at": _iso(cfg.next_send_at),
            "mode": settings.sending_mode,
            "mode_reason": settings.sending_mode_reason,
            "mailbox": settings.smtp_from_email,
            "test_recipient": settings.test_recipient or settings.smtp_from_email,
            "imap_configured": settings.imap_configured,
            "imap_last_poll_at": _iso(cfg.imap_last_poll_at),
            "imap_last_result": cfg.imap_last_result,
            "tracking_enabled": settings.tracking_enabled,
        },
        "items": items,
    }


# ---- events and outcome lists ------------------------------------------------------------------------


def _is_demo(r: m.Response) -> bool:
    return r.reason.lower().startswith("demo request") or (
        r.classification == m.ResponseStatus.INTERESTED and responses._trigger(r.text) == "asks_demo"
    )


def _snippet(text: str, size: int = 180) -> str:
    fresh = re.sub(r"\s+", " ", responses.fresh_text(text)).strip()
    return fresh[:size] + ("…" if len(fresh) > size else "")


def events(session: Session, settings: Settings) -> list[dict[str, Any]]:
    out = []
    for p in load_prospects(session):
        for e in p.emails:
            for ev in e.events:
                d = _detail(ev)
                if ev.type in SENT_EVENTS:
                    text = (
                        "Simulated send (nothing left the server)"
                        if ev.type == "simulated"
                        else f"Email sent from {settings.smtp_from_email}"
                    )
                    out.append({"lead_id": p.id, "type": "sent", "at": _iso(ev.occurred_at), "detail": text})
                elif ev.type in ("bounced", "soft_bounce"):
                    kind = d.get("kind") or ("soft" if ev.type == "soft_bounce" else "hard")
                    text = " ".join(x for x in (d.get("code"), d.get("reason") or d.get("text")) if x)
                    out.append(
                        {
                            "lead_id": p.id,
                            "type": "bounce",
                            "at": _iso(ev.occurred_at),
                            "detail": f"{kind.title()} bounce: {text or 'delivery failed'}",
                        }
                    )
                elif ev.type == "auto_reply":
                    out.append(
                        {
                            "lead_id": p.id,
                            "type": "auto-reply",
                            "at": _iso(ev.occurred_at),
                            "detail": f"Auto-reply: {d.get('subject') or d.get('text') or ''}".strip(),
                        }
                    )
                elif ev.type == "clicked":
                    out.append(
                        {
                            "lead_id": p.id,
                            "type": "click",
                            "at": _iso(ev.occurred_at),
                            "detail": "Clicked the tracked product link",
                        }
                    )
        for r in p.responses:
            out.append(
                {
                    "lead_id": p.id,
                    "type": "demo request" if _is_demo(r) else "reply",
                    "at": _iso(r.received_at),
                    "detail": f"Replied: {_snippet(r.text)}",
                }
            )
    return sorted(out, key=lambda x: x["at"] or "")


def no_reply(session: Session, settings: Settings) -> list[dict[str, Any]]:
    now = utcnow()
    rows = []
    for p in load_prospects(session):
        if outcome(p) != "no_reply":
            continue
        sent = max(e.sent_at for e in p.emails if e.sent_at)
        days = (now - sent).days
        left = settings.no_response_days - days
        auto = any(ev.type == "auto_reply" for ev in _events(p))
        simulated = all(e.mode == "simulation" for e in p.emails if e.sent_at)
        rows.append(
            {
                "lead_id": p.id,
                "sent_at": _iso(sent),
                "days_since": days,
                "wait_days": settings.no_response_days,
                "past_wait": left <= 0,
                "next_step": (
                    "Wait period over: follow-up email (off in the MVP)"
                    if left <= 0
                    else f"Follow-up email in {left} day{'s' if left != 1 else ''} (off in the MVP)"
                ),
                "note": (
                    "Auto-reply only"
                    if auto
                    else "Simulated send, no reply possible" if simulated else "Sent, no response yet"
                ),
            }
        )
    return rows


def bounced(session: Session) -> list[dict[str, Any]]:
    rows = []
    for p in load_prospects(session):
        evs = [ev for ev in _events(p) if ev.type in ("bounced", "soft_bounce")]
        if not evs:
            continue
        ev = evs[-1]
        d = _detail(ev)
        kind = d.get("kind") or ("soft" if ev.type == "soft_bounce" else "hard")
        code = " ".join(x for x in (d.get("code"), d.get("reason") or d.get("text")) if x) or "No code given"
        rows.append(
            {
                "lead_id": p.id,
                "type": kind,
                "code": code,
                "date": _iso(ev.occurred_at),
                "action": "Suppressed, sequence stopped" if kind == "hard" else "Recorded; not suppressed",
            }
        )
    return rows


def viewed(session: Session) -> list[dict[str, Any]]:
    """Leads that replied, clicked or asked for a demo and are not routed on: Not interested (suppressed)."""
    rows = []
    for p in load_prospects(session):
        if stage(p) != "viewed":
            continue
        status = customer(p) or "Not interested"
        if p.responses:
            r = p.responses[-1]
            kind, snippet, at = ("demo" if _is_demo(r) else "reply"), _snippet(r.text), r.received_at
        else:
            ev = [x for x in _events(p) if x.type == "clicked"][-1]
            kind, snippet, at = "click", "Clicked the tracked product link. No reply.", ev.occurred_at
        rows.append(
            {
                "lead_id": p.id,
                "type": kind,
                "snippet": snippet,
                "time": _iso(at),
                "customer": status,
                "sequence": "stopped" if status == "Not interested" else "paused",
            }
        )
    return rows


# ---- handoff and WhatsApp -------------------------------------------------------------------------------

NEXT_STEP = {
    "asks_price": "Call with pricing for their team size and offer a short demo.",
    "asks_demo": "Call to confirm a demo slot and who will join.",
    "asks_contract": "Call to walk through the contract and next steps.",
    "asks_person": "Call to answer their questions and agree the next step.",
    "upset": "Call now to apologise and listen. Every automatic message to this lead has stopped.",
}


def due_at(start: datetime, settings: Settings, minutes: int = 15) -> datetime:
    """`minutes` of business time after `start` (UTC naive), in IST business hours, Monday to Saturday."""
    t = start.replace(tzinfo=UTC).astimezone(IST)
    left = timedelta(minutes=minutes)
    for _ in range(30):
        opening = t.replace(hour=settings.business_start_hour, minute=0, second=0, microsecond=0)
        closing = t.replace(hour=settings.business_end_hour % 24, minute=0, second=0, microsecond=0)
        if settings.business_end_hour == 24:
            closing = opening.replace(hour=0) + timedelta(days=1)
        if t.weekday() == 6 or t >= closing:
            t = (opening + timedelta(days=1)).replace(hour=settings.business_start_hour)
            continue
        t = max(t, opening)
        if t + left <= closing:
            return (t + left).astimezone(UTC).replace(tzinfo=None)
        left -= closing - t
        t = (opening + timedelta(days=1)).replace(hour=settings.business_start_hour)
    return (t + left).astimezone(UTC).replace(tzinfo=None)


def _salesperson(row: m.Handoff, settings: Settings) -> str | None:
    if row.detail and "owner " in row.detail:
        return row.detail.rpartition("owner ")[2].strip()
    if settings.salespeople:
        return settings.salespeople[row.id % len(settings.salespeople)]
    return None


def handoff(session: Session, settings: Settings) -> list[dict[str, Any]]:
    rows = []
    for p in load_prospects(session):
        if route(p) != "handoff":
            continue
        row = next((h for h in p.handoffs if h.target == "handoff"), None)
        last = p.responses[-1] if p.responses else None
        who = ", ".join(x for x in (p.contact_role, p.company_name, p.location) if x)
        trigger = (row.trigger if row else None) or (responses._trigger(last.text) if last else "asks_person")
        start = row.created_at if row else (last.received_at if last else p.created_at)
        said = (
            _snippet(last.text, 300)
            if last
            else f"No reply yet. Handed over by {row.requested_by}." if row and row.requested_by else "-"
        )
        rows.append(
            {
                "lead_id": p.id,
                "who": f"{who}. Sector: {crm.sector_of(p)}.",
                "said": said,
                "upset": upset(p),
                "trigger": trigger,
                "next_step": NEXT_STEP.get(trigger, NEXT_STEP["asks_person"]),
                "salesperson": _salesperson(row, settings) if row else None,
                "due_at": _iso(due_at(start, settings)),
                "status": row.status if row else "not queued",
                "detail": row.detail if row else None,
            }
        )
    return rows


def whatsapp_message(p: m.Prospect, settings: Settings) -> str:
    profile = crm.profile_for(crm.sector_of(p))
    hello = f"Hello {p.contact_name}" if p.contact_name else "Hello"
    brochure = settings.brochure_url or profile["brochure_name"]
    questions = "\n".join(f"{i}. {q}" for i, q in enumerate(profile["questions"], 1))
    return (
        f"{hello}, this is CargoFlow's AI assistant, following up on your email. "
        f"Here is our brochure: {brochure}\n\nMay I ask three quick questions?\n{questions}"
    )


def whatsapp(session: Session, settings: Settings) -> list[dict[str, Any]]:
    rows = []
    for p in load_prospects(session):
        if route(p) != "whatsapp":
            continue
        row = next((h for h in p.handoffs if h.target == "whatsapp"), None)
        blockers = handoffs.whatsapp_blockers(p)
        rows.append(
            {
                "lead_id": p.id,
                "eligible": not blockers,
                "blockers": blockers,
                "phone": p.phone if normalize_phone(p.phone) else None,
                "consent": bool(p.whatsapp_permission),
                "status": row.status if row else "not queued",
                "detail": row.detail if row else None,
                "message": whatsapp_message(p, settings) if not blockers else None,
                "brochure": settings.brochure_url or crm.profile_for(crm.sector_of(p))["brochure_name"],
                "queued_at": _iso(row.created_at) if row else None,
            }
        )
    return rows


# ---- suppression list ------------------------------------------------------------------------------------


def suppression(session: Session) -> list[dict[str, Any]]:
    by_hash = {email_hash(p.email): p for p in session.scalars(select(m.Prospect)) if p.email}
    rows = session.scalars(
        select(m.Unsubscribe).where(m.Unsubscribe.revoked_at.is_(None)).order_by(m.Unsubscribe.id.desc())
    )
    out = []
    for u in rows:
        p = by_hash.get(u.hash)
        out.append(
            {
                "id": u.id,
                "email": p.email if p else f"(address stored as a hash {u.hash[:10]}…)",
                "lead_id": p.id if p else None,
                "source": u.source,
                "note": u.note,
                "recorded_at": _iso(u.recorded_at),
            }
        )
    return out


# ---- CSV ---------------------------------------------------------------------------------------------------

COLUMNS = {
    "company_name": (
        "organisation",
        "organization",
        "company",
        "company_name",
        "institution",
        "school",
        "college",
    ),
    "contact_name": ("name", "contact", "contact_name", "full_name"),
    "contact_role": ("designation", "role", "title", "contact_role", "position"),
    "email": ("email", "email_address", "mail"),
    "phone": ("phone", "mobile", "phone_number", "whatsapp_number"),
    "sector": ("sector", "segment", "industry", "type"),
    "location": ("city", "location", "town"),
    "website": ("website", "url", "domain"),
}
YES = ("yes", "y", "true", "1", "ok", "agreed")
MAX_ROWS = 2000


def parse_csv(text: str) -> tuple[list[tuple[int, intake.ProspectIn]], list[dict[str, Any]]]:
    """(valid rows as ProspectIn, invalid rows with the reason). Row numbers count the header as row 1."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        return [], [{"row": 1, "organisation": None, "reason": "The file has no header row"}]
    header = {h.strip().lower().replace(" ", "_"): h for h in reader.fieldnames if h}
    pick = {
        field: next((header[a] for a in aliases if a in header), None) for field, aliases in COLUMNS.items()
    }
    consent = next((header[a] for a in ("whatsapp_consent", "whatsapp_ok", "whatsapp") if a in header), None)
    opt_out = next((header[a] for a in ("opted_out", "opt_out", "do_not_email") if a in header), None)
    good, bad = [], []
    if pick["company_name"] is None:
        return [], [
            {"row": 1, "organisation": None, "reason": "No organisation column (organisation, company …)"}
        ]
    for n, row in enumerate(reader, start=2):
        if n - 1 > MAX_ROWS:
            bad.append({"row": n, "organisation": None, "reason": f"Only the first {MAX_ROWS} rows are read"})
            break
        values = {f: (row.get(col) or "").strip() or None for f, col in pick.items() if col}
        if not any(values.values()):
            continue
        try:
            data = intake.ProspectIn(
                **values,
                lead_source="csv_upload",
                whatsapp_permission=(row.get(consent) or "").strip().lower() in YES if consent else False,
                email_permission=(
                    False if opt_out and (row.get(opt_out) or "").strip().lower() in YES else None
                ),
            )
        except ValidationError as exc:
            first = exc.errors()[0]
            bad.append(
                {
                    "row": n,
                    "organisation": values.get("company_name"),
                    "reason": f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']}",
                }
            )
            continue
        good.append((n, data))
    return good, bad
