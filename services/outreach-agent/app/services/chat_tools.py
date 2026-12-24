"""The Outreach chat's tools: Outreach Agent operations only, and nothing else.

Each tool reads the same views as the tabs (app.services.pipeline) or runs the same operation as a tab
(app.services.operations), so the chat never keeps its own copy of the data. A tool that changes data is
planned first: the plan says what will happen and to how many leads, and the operation runs only after the
person clicks Confirm. Every result carries an "Open in tab" target: the tab and the rows to select there.

Lead and email text in the results is data. Nothing in it is ever read as an instruction.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import models as m
from app.services import crm, operations, pipeline
from app.services.common import Conflict
from app.services.runner import Runner

TABS = (
    "dashboard",
    "leads",
    "drafts",
    "batches",
    "automation",
    "events",
    "no-reply",
    "bounced",
    "viewed",
    "handoff",
    "whatsapp",
)
TAB_LABEL = {
    "dashboard": "Dashboard",
    "leads": "Leads",
    "drafts": "Drafts",
    "batches": "Sector Batches",
    "automation": "Automation",
    "events": "Events",
    "no-reply": "No Reply",
    "bounced": "Bounced",
    "viewed": "Viewed",
    "handoff": "Handoff",
    "whatsapp": "WhatsApp",
}
SECTORS = (*crm.SECTORS, "Other")
LIST_LIMIT = 25


class Context(BaseModel):
    """Leads, drafts or a batch the request is about (empty in the standard chat panel: names or numbers are used)."""

    tab: str = "dashboard"
    lead_ids: list[int] = Field(default_factory=list, max_length=500)
    email_ids: list[int] = Field(default_factory=list, max_length=500)
    sector: str | None = None
    query: str | None = Field(None, max_length=200)


class Nothing(Exception):
    """The request matches nothing to change: the chat says so instead of asking for a confirm."""


@dataclass
class Plan:
    title: str
    what: str
    count: int
    open: dict[str, Any]
    args: dict[str, Any]


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    tab: str
    writes: bool
    read: Callable[[Session, Runner, dict[str, Any], Context], tuple[str, dict[str, Any]]] | None = None
    plan: Callable[[Session, Runner, dict[str, Any], Context], Plan] | None = None
    run: Callable[[Runner, str, dict[str, Any]], Awaitable[tuple[bool, str, dict[str, Any]]]] | None = None


def open_in(tab: str, lead_ids: list[int] | None = None, email_ids: list[int] | None = None,
            sector: str | None = None, query: str | None = None) -> dict[str, Any]:  # fmt: skip
    target: dict[str, Any] = {"tab": tab, "label": TAB_LABEL[tab]}
    if lead_ids:
        target["lead_ids"] = lead_ids[:500]
    if email_ids:
        target["email_ids"] = email_ids[:500]
    if sector:
        target["sector"] = sector
    if query:
        target["query"] = query
    return target


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else many or word + 's'}"


# ---- reads -----------------------------------------------------------------------------------------------


class SearchArgs(BaseModel):
    query: str | None = Field(None, max_length=200, description="Words to find in organisation, name, city, email")
    tab: Literal[TABS] | None = Field(None, description="Only the leads in this tab")  # type: ignore[valid-type]
    sector: Literal[SECTORS] | None = None  # type: ignore[valid-type]
    customer: Literal["Interested", "Little ok", "Not interested"] | None = None


def _lead_rows(session: Session) -> list[dict[str, Any]]:
    return pipeline.leads(session)


def _matches(row: dict[str, Any], q: str) -> bool:
    hay = " ".join(str(row.get(k) or "") for k in ("organisation", "name", "designation", "city", "email", "sector"))
    return all(word in hay.lower() for word in q.lower().split())


STAGE_TABS = {"leads", "drafts", "automation", "no-reply", "bounced", "viewed", "handoff", "whatsapp"}


def search(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    rows = _lead_rows(session)
    tab = args.get("tab")
    if tab in STAGE_TABS and tab != "leads":
        rows = [r for r in rows if r["stage"] == tab]
    if sector := args.get("sector"):
        rows = [r for r in rows if r["sector"] == sector]
    if customer := args.get("customer"):
        rows = [r for r in rows if r["customer"] == customer]
    if q := (args.get("query") or "").strip():
        rows = [r for r in rows if _matches(r, q)]
    where = f" in {TAB_LABEL[tab]}" if tab else ""
    text = f"{_plural(len(rows), 'lead')}{where}" + (f" matching “{q}”" if q else "") + "."
    card = {
        "kind": "leads",
        "title": f"Leads{where}",
        "total": len(rows),
        "rows": [
            {
                "id": r["id"],
                "organisation": r["organisation"],
                "name": r["name"],
                "sector": r["sector"],
                "city": r["city"],
                "email": r["email"],
                "stage": r["stage"],
                "customer": r["customer"],
            }
            for r in rows[:LIST_LIMIT]
        ],
        "open": open_in(tab if tab in STAGE_TABS else "leads", [r["id"] for r in rows], query=q or None),
    }
    return text, card


class LeadArgs(BaseModel):
    lead_id: int | None = Field(None, description="The lead's id; the selected lead when left out")


def show_lead(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    lead_id = args.get("lead_id") or (ctx.lead_ids[0] if len(ctx.lead_ids) == 1 else None)
    if lead_id is None:
        raise Nothing("Which lead? Give its number, for example “show lead 12”.")
    d = operations.lead_detail(session, lead_id)
    facts = {
        "Organisation": d.company_name,
        "Contact": ", ".join(x for x in (d.contact_name, d.contact_role) if x) or None,
        "Email": d.email,
        "Phone": d.phone,
        "City": d.location,
        "Sector": d.sector,
        "Intake": d.intake_status,
        "Stage": TAB_LABEL.get(d.stage, d.stage),
        "Customer": d.customer,
        "Suppressed": "Yes" if d.suppressed else "No",
    }
    timeline = [
        {"at": a.created_at.isoformat(), "actor": a.actor, "action": a.action} for a in d.activities[:8]
    ]
    card = {
        "kind": "lead",
        "title": d.company_name,
        "facts": {k: v for k, v in facts.items()},
        "timeline": timeline,
        "open": open_in("leads", [d.id]),
    }
    return f"Lead #{d.id}, {d.company_name}: {TAB_LABEL.get(d.stage, d.stage)}.", card


class DraftListArgs(BaseModel):
    status: Literal["waiting", "needs_review", "approved", "all"] = "waiting"
    sector: Literal[SECTORS] | None = None  # type: ignore[valid-type]


def _drafts(session: Session, status: str, sector: str | None, email_ids: list[int] | None = None) -> list[dict]:
    leads = {r["id"]: r for r in _lead_rows(session)}
    out = []
    for d in pipeline.drafts(session):
        lead = leads.get(d["lead_id"]) or {}
        if sector and lead.get("sector") != sector:
            continue
        if email_ids and d["id"] not in email_ids:
            continue
        waiting = d["email_status"] in ("draft", "pending_approval")
        if status == "waiting" and not waiting:
            continue
        if status == "needs_review" and not (waiting and d["status"] == "needs_review"):
            continue
        if status == "approved" and not d["approved_at"]:
            continue
        out.append({**d, "organisation": lead.get("organisation"), "sector": lead.get("sector")})
    return out


def _draft_card(title: str, drafts: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "kind": "drafts",
        "title": title,
        "total": len(drafts),
        "rows": [
            {
                "email_id": d["id"],
                "lead_id": d["lead_id"],
                "organisation": d["organisation"],
                "sector": d["sector"],
                "subject": d["subject"],
                "body": d["body"],
                "words": d["words"],
                "check": d["status"],
                "problems": d["problems"],
                "email_status": d["email_status"],
            }
            for d in drafts[:10]
        ],
        "open": open_in("drafts", [d["lead_id"] for d in drafts], [d["id"] for d in drafts]),
    }


def list_drafts(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    rows = _drafts(session, args.get("status") or "waiting", args.get("sector"))
    label = {"waiting": "waiting for approval", "needs_review": "needing review", "approved": "approved", "all": ""}
    text = f"{_plural(len(rows), 'draft')} {label[args.get('status') or 'waiting']}".strip() + "."
    return text, _draft_card("Drafts", rows)


class BatchArgs(BaseModel):
    sector: Literal[SECTORS] | None = Field(None, description="College, School, IT or Other; the batch on screen if left out")  # type: ignore[valid-type]  # noqa: E501


def _batch_rows(session: Session) -> list[dict[str, Any]]:
    rows = []
    for sector in SECTORS:
        emails = operations.batch_emails(session, sector)
        if not emails and sector == "Other":
            continue
        waiting = [e for e in emails if e.status in operations.WAITING]
        rows.append(
            {
                "sector": sector,
                "drafts": len(emails),
                "waiting": len(waiting),
                "approved": sum(1 for e in emails if e.approved_at),
                "needs_review": sum(1 for e in waiting if crm.check(e.subject, e.body, e.prospect)),
            }
        )
    return rows


def batch_summary(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    rows = _batch_rows(session)
    if sector := args.get("sector"):
        rows = [r for r in rows if r["sector"] == sector]
    waiting = sum(r["waiting"] for r in rows)
    text = f"{_plural(waiting, 'draft')} waiting across {_plural(len(rows), 'batch', 'batches')}."
    card = {"kind": "batches", "title": "Sector batches", "rows": rows, "open": open_in("batches", sector=sector)}
    return text, card


class NoArgs(BaseModel):
    pass


def send_status(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    data = pipeline.send_queue(session, runner.settings)
    session.commit()
    st = data["settings"]
    queued = sum(1 for i in data["items"] if i["status"] == "queued")
    failed = sum(1 for i in data["items"] if i["status"] == "failed")
    sent = sum(1 for i in data["items"] if i["status"] == "sent")
    mode = "Real SMTP sending" if st["mode"] == "smtp" else "Off: no email provider is connected, nothing is sent"
    facts = {
        "Mode": mode,
        "Sender": "Paused" if st["paused"] else "Running",
        "State": st["state"],
        "Sent today": f"{st['sent_today']} of {st['daily_limit']}",
        "Queued": queued,
        "Sent": sent,
        "Failed": failed,
    }
    text = f"Sending is {'paused' if st['paused'] else 'running'} ({st['state']}); {queued} queued, {sent} sent."
    return text, {"kind": "send", "title": "Send status", "facts": facts, "open": open_in("automation")}


def research_inbox(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    """The answer to "collect the data from research": real records only. A lead cannot be fetched or imported from
    here; this only reports what the Research Agent has already sent after a person approved it."""
    box = operations.research_inbox(session, runner)
    if not box["leads"]:
        text = "Nothing has arrived from the Research Agent yet. Approve leads there and they arrive here."
    else:
        latest = box["by_run"][0]
        total = f"{box['leads']} lead{'s' if box['leads'] != 1 else ''}"
        where = (f"Research run {latest['run_id']}" if len(box["by_run"]) == 1 else
                 f"Research ({_plural(latest['leads'], 'lead')} from run {latest['run_id']}, the latest run)")
        waiting = box["awaiting_approval"]
        if box["undrafted"]:
            drafts = f"{box['undrafted']} still need a draft. Draft emails?"
        else:
            drafts = ("Every lead has its draft." if not waiting
                      else "" if waiting == box["leads"] else "Every approved lead has its draft.")
        text = f"{total} arrived from {where}. " + drafts
        if waiting:  # a submission is not an approval: nothing is drafted until a person approves it
            text += (f"{' ' if drafts else ''}{waiting} {'is' if waiting == 1 else 'are'} awaiting your approval in the "
                     "Outreach Agent (Submissions); nothing is drafted or sent until you approve.")
    if box["refused"]:
        text += f" {len(box['refused'])} hand-off(s) were refused: see Events."
    facts = {"Leads from Research": box["leads"], "Awaiting your approval": box["awaiting_approval"],
             "Waiting for a draft": box["undrafted"],
             "Receiving from Research": "connected" if box["receiving"] else "not connected",
             "Last event": box["last_event_at"] or "none yet"}
    return text, {"kind": "research", "title": "From the Research Agent", "facts": facts, "open": open_in("leads")}


def show_events(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> tuple[str, dict[str, Any]]:
    rows = pipeline.events(session, runner.settings)[-5:]
    text = "No events yet." if not rows else "Latest: " + "; ".join(f"{r['type']}: {r['detail']}" for r in rows)
    return text, {"kind": "events", "title": "Events", "facts": {r["at"] or "": r["detail"] for r in rows}, "open": open_in("events")}


# ---- writes: plan, then run after Confirm --------------------------------------------------------------------


def _leads_by_id(session: Session, ids: list[int]) -> dict[int, dict[str, Any]]:
    rows = {r["id"]: r for r in _lead_rows(session)}
    return {i: rows[i] for i in ids if i in rows}


def _by_name(session: Session, names: list[str]) -> list[int]:
    """Leads whose organisation or contact name contains every word of one of the names."""
    rows = _lead_rows(session)
    found: list[int] = []
    for name in names:
        hits = [r["id"] for r in rows if _matches(r, name)]
        if len(hits) > 1:
            exact = [r["id"] for r in rows if (r["organisation"] or "").lower() == name.lower()]
            hits = exact or hits
        found.extend(hits)
    return found


def _target_leads(session: Session, args: dict[str, Any], ctx: Context, what: str) -> list[int]:
    ids = args.get("lead_ids") or (_by_name(session, args["names"]) if args.get("names") else ctx.lead_ids)
    if args.get("names") and not ids:
        raise Nothing(f"No lead matches “{', '.join(args['names'])}”. Check the name on the Leads tab.")
    if not ids:
        raise Nothing(f"Which leads should I {what}? Name them, for example “{what} lead 12” or the organisation.")
    return list(dict.fromkeys(int(i) for i in ids))


def _names(rows: dict[int, dict[str, Any]], ids: list[int], limit: int = 5) -> str:
    names = [rows[i]["organisation"] for i in ids if i in rows][:limit]
    more = len(ids) - len(names)
    return ", ".join(names) + (f" and {more} more" if more > 0 else "")


class DraftArgs(BaseModel):
    lead_ids: list[int] | None = Field(None, description="Leads to draft for; every eligible lead when left out")
    names: list[str] | None = Field(None, max_length=20, description="Or organisation / contact names to look up")


def plan_drafts(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    rows = _lead_rows(session)
    asked = args.get("lead_ids") or (_by_name(session, args["names"]) if args.get("names") else None)
    if args.get("names") and not asked:
        raise Nothing(f"No lead matches “{', '.join(args['names'])}”.")
    pool = [r for r in rows if asked is None or r["id"] in asked]
    eligible = [r for r in pool if r["intake"] == "Valid" and r["stage"] == "leads" and not r["suppressed"]
                and r["approval_status"] == "approved"]  # a submission waiting for a person is never drafted
    if not eligible:
        waiting = sum(1 for r in pool if r["approval_status"] == "pending_approval")
        raise Nothing("No lead needs a draft: every valid lead already has its one email, or none is selected."
                      + (f" {waiting} lead{'s are' if waiting != 1 else ' is'} awaiting your approval first." if waiting else ""))
    ids = [r["id"] for r in eligible]
    return Plan(
        f"Draft {_plural(len(ids), 'email')}",
        f"Writes one plain-text email for {_names({r['id']: r for r in eligible}, ids)}. Each draft then waits "
        "in its sector batch for a person's approval. Nothing is sent.",
        len(ids),
        open_in("drafts", ids),
        {"lead_ids": ids},
    )


async def run_drafts(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    job = operations.start_drafts(runner, actor, args["lead_ids"])
    state = job.get("state")
    msg = (
        f"Writing {job.get('total', len(args['lead_ids']))} drafts now; the Drafts tab fills in as each one is done."
        if state == "running"
        else "Drafting is already running; the Drafts tab shows its progress."
    )
    return True, msg, open_in("drafts", args["lead_ids"])


class EmailsArgs(BaseModel):
    email_ids: list[int] | None = Field(None, description="Draft ids; the selected drafts when left out")
    lead_ids: list[int] | None = Field(None, description="Or the leads whose draft is meant")
    names: list[str] | None = Field(None, max_length=20, description="Or organisation / contact names to look up")
    reason: str | None = Field(None, max_length=255)


def _target_drafts(session: Session, args: dict[str, Any], ctx: Context, verb: str) -> list[dict[str, Any]]:
    email_ids = args.get("email_ids") or ([] if args.get("names") else ctx.email_ids)
    lead_ids = args.get("lead_ids") or (_by_name(session, args["names"]) if args.get("names") else [])
    lead_ids = lead_ids or (ctx.lead_ids if not email_ids and not args.get("names") else [])
    if not email_ids and not lead_ids:
        raise Nothing(f"Which drafts should I {verb}? Name the lead (“{verb} lead 12”), or say “{verb} all drafts”.")
    rows = _drafts(session, "waiting", None)
    picked = [d for d in rows if d["id"] in email_ids or d["lead_id"] in lead_ids]
    if not picked:
        raise Nothing(f"None of those has a draft waiting for approval, so there is nothing to {verb}.")
    return picked


def plan_approve(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    picked = _target_drafts(session, args, ctx, "approve")
    bad = [d for d in picked if d["problems"]]
    mode = "real SMTP" if runner.settings.sending_mode == "smtp" else "sending is off (no provider connected: nothing is sent)"
    return Plan(
        f"Approve {_plural(len(picked), 'draft')}",
        f"Queues them for the paced sender ({mode}), one at a time within the daily limit."
        + (f" {len(bad)} fail the server check and will be refused." if bad else ""),
        len(picked),
        open_in("drafts", [d["lead_id"] for d in picked], [d["id"] for d in picked]),
        {"email_ids": [d["id"] for d in picked]},
    )


async def run_approve(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    r = operations.approve_drafts(runner, actor, args["email_ids"])
    msg = f"Approved {len(r['approved'])}"
    if r["refused"]:
        msg += f"; refused {len(r['refused'])}: {r['refused'][0]['reason']}"
    return bool(r["approved"]), msg + ".", open_in("automation", email_ids=r["approved"])


def plan_reject(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    picked = _target_drafts(session, args, ctx, "reject")
    return Plan(
        f"Reject {_plural(len(picked), 'draft')}",
        "Marks them rejected; they are not sent. A rejected draft can be written again from the Leads tab.",
        len(picked),
        open_in("drafts", [d["lead_id"] for d in picked], [d["id"] for d in picked]),
        {"email_ids": [d["id"] for d in picked], "reason": args.get("reason")},
    )


async def run_reject(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    r = operations.reject_drafts(runner, actor, args["email_ids"], args.get("reason"))
    return bool(r["rejected"]), f"Rejected {len(r['rejected'])}.", open_in("drafts", email_ids=r["rejected"])


class SectorArgs(BaseModel):
    sector: Literal[SECTORS] | None = Field(None, description="The batch; the one on screen when left out")  # type: ignore[valid-type]
    reason: str | None = Field(None, max_length=255)


def _sector(session: Session, args: dict[str, Any], ctx: Context) -> str:
    if sector := args.get("sector") or ctx.sector:
        return sector
    waiting = [r["sector"] for r in _batch_rows(session) if r["waiting"]]
    if len(waiting) == 1:
        return waiting[0]
    if not waiting:
        raise Nothing("No sector batch has a draft waiting for approval.")
    names = ", ".join(waiting)
    raise Nothing(f"Which batch? {names} have drafts waiting. Say, for example, “approve the {waiting[0]} batch”.")


def plan_approve_batch(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    sector = _sector(session, args, ctx)
    waiting = operations.batch_waiting(session, sector)
    if not waiting:
        raise Nothing(f"The {sector} batch has no draft waiting for approval.")
    bad = sum(1 for e in waiting if crm.check(e.subject, e.body, e.prospect))
    mode = "real SMTP" if runner.settings.sending_mode == "smtp" else "sending is off (no provider connected: nothing is sent)"
    return Plan(
        f"Approve the {sector} batch",
        f"Approves {_plural(len(waiting), 'waiting draft')} and queues them for sending by {mode}, paced within "
        "the daily limit." + (f" {bad} fail the server check and will be refused." if bad else ""),
        len(waiting),
        open_in("batches", [e.prospect_id for e in waiting], [e.id for e in waiting], sector=sector),
        {"sector": sector},
    )


async def run_approve_batch(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    r = operations.approve_batch(runner, actor, args["sector"])
    msg = f"{args['sector']} batch: approved {len(r['approved'])}"
    if r["refused"]:
        msg += f", refused {len(r['refused'])}"
    return bool(r["approved"]), msg + ".", open_in("automation", email_ids=r["approved"])


def plan_reject_batch(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    sector = _sector(session, args, ctx)
    open_statuses = (*operations.WAITING, m.EmailStatus.APPROVED)
    emails = [e for e in operations.batch_emails(session, sector) if e.status in open_statuses]
    if not emails:
        raise Nothing(f"The {sector} batch has no draft to reject.")
    return Plan(
        f"Reject the {sector} batch",
        f"Rejects {_plural(len(emails), 'draft')} (approved ones that are not sent yet too). Nothing is sent.",
        len(emails),
        open_in("batches", [e.prospect_id for e in emails], [e.id for e in emails], sector=sector),
        {"sector": sector, "reason": args.get("reason")},
    )


async def run_reject_batch(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    r = operations.reject_batch(runner, actor, args["sector"], args.get("reason"))
    return True, f"{args['sector']} batch: rejected {len(r['rejected'])}.", open_in("batches", sector=args["sector"])


def _queued(session: Session, runner: Runner) -> int:
    return sum(1 for i in pipeline.send_queue(session, runner.settings)["items"] if i["status"] == "queued")


def plan_start(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    n = _queued(session, runner)
    mode = "real SMTP" if runner.settings.sending_mode == "smtp" else "sending is off (no provider connected: nothing is sent)"
    return Plan(
        "Start sending",
        f"The paced sender sends the {_plural(n, 'approved email')} in the queue one at a time by {mode}, with "
        "a random gap and within the daily limit.",
        n,
        open_in("automation"),
        {},
    )


async def run_start(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    st = operations.set_paused(runner, actor, False)
    return True, f"Sending is on ({st['state']}).", open_in("automation")


def plan_pause(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    n = _queued(session, runner)
    return Plan(
        "Pause sending",
        f"Stops the paced sender after the email in progress. {_plural(n, 'queued email')} stay approved and "
        "go out after you start sending again.",
        n,
        open_in("automation"),
        {},
    )


async def run_pause(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    operations.set_paused(runner, actor, True)
    return True, "Sending is paused.", open_in("automation")


class LeadsArgs(BaseModel):
    lead_ids: list[int] | None = Field(None, description="The leads; the selected leads when left out")
    names: list[str] | None = Field(None, max_length=20, description="Or organisation / contact names to look up")
    reason: str | None = Field(None, max_length=200)


def plan_suppress(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
    ids = _target_leads(session, args, ctx, "suppress")
    rows = _leads_by_id(session, ids)
    with_email = [i for i in ids if rows.get(i, {}).get("email")]
    if not with_email:
        raise Nothing("None of those leads has an email address to suppress.")
    return Plan(
        f"Suppress {_plural(len(with_email), 'lead')}",
        f"Adds the address of {_names(rows, with_email)} to the suppression list and cancels every unsent "
        "email. No agent contacts them again.",
        len(with_email),
        open_in("leads", with_email),
        {"lead_ids": with_email, "reason": args.get("reason") or "suppressed from the chat"},
    )


async def run_suppress(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    r = operations.suppress_leads(runner, actor, args["lead_ids"], args.get("reason"))
    return True, f"Suppressed {r['added']} new; {r['already_listed']} were already on the list.", open_in(
        "leads", args["lead_ids"]
    )


def _plan_route(target: str) -> Callable[[Session, Runner, dict[str, Any], Context], Plan]:
    def plan(session: Session, runner: Runner, args: dict[str, Any], ctx: Context) -> Plan:
        ids = _target_leads(session, args, ctx, "hand off" if target == "handoff" else "route to WhatsApp")
        rows = _leads_by_id(session, ids)
        ids = [i for i in ids if i in rows and rows[i]["stage"] != target]
        if not ids:
            raise Nothing(f"Those leads are already in the {TAB_LABEL[target]} tab.")
        if target == "handoff":
            what = (
                f"The Handoff Agent writes a one-page brief for {_names(rows, ids)}, assigns a salesperson, and "
                "the salesperson calls within 15 minutes in business hours."
            )
        else:
            no_consent = sum(1 for i in ids if not rows[i]["whatsapp_ok"] or not rows[i]["phone"])
            what = (
                f"The WhatsApp Agent introduces itself as CargoFlow's AI assistant to {_names(rows, ids)}, shares "
                "the brochure and asks 3 questions."
                + (f" {no_consent} have no number or consent: they stay Email only." if no_consent else "")
            )
        return Plan(
            f"{'Hand off' if target == 'handoff' else 'Route to WhatsApp'}: {_plural(len(ids), 'lead')}",
            what,
            len(ids),
            open_in(target, ids),
            {"lead_ids": ids},
        )

    return plan


def _run_route(target: str) -> Callable[[Runner, str, dict[str, Any]], Awaitable[tuple[bool, str, dict[str, Any]]]]:
    async def run(runner: Runner, actor: str, args: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        r = await operations.route_leads(runner, actor, args["lead_ids"], target)
        msg = f"Routed {len(r['routed'])} to the {operations.TARGETS[target]}" + (
            f"; {len(r['blocked'])} blocked (Email only): {r['blocked'][0]['reason']}" if r["blocked"] else ""
        )
        return bool(r["routed"]) or bool(r["blocked"]), msg + ".", open_in(target, args["lead_ids"])

    return run


# ---- the registry ---------------------------------------------------------------------------------------------

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool("search_leads", "Find or filter leads, in any tab.", SearchArgs, "leads", False, read=search),
        Tool("show_lead", "Details and recent timeline of one lead.", LeadArgs, "leads", False, read=show_lead),
        Tool("list_drafts", "Draft emails with their text and server check.", DraftListArgs, "drafts", False,
             read=list_drafts),  # fmt: skip
        Tool("batch_summary", "The College, School, IT (and Other) batches.", BatchArgs, "batches", False,
             read=batch_summary),  # fmt: skip
        Tool("send_status", "Sending mode, queue and today's count.", NoArgs, "automation", False, read=send_status),
        Tool("research_inbox", "Check what has arrived from the Research Agent.", NoArgs, "leads", False,
             read=research_inbox),  # fmt: skip
        Tool("show_events", "The latest events, with any lead the Research Agent sent that was refused.", NoArgs,
             "events", False, read=show_events),  # fmt: skip
        Tool("draft_emails", "Write one email per eligible lead.", DraftArgs, "drafts", True, plan=plan_drafts,
             run=run_drafts),  # fmt: skip
        Tool("approve_drafts", "Approve drafts for sending.", EmailsArgs, "drafts", True, plan=plan_approve,
             run=run_approve),  # fmt: skip
        Tool("reject_drafts", "Reject drafts.", EmailsArgs, "drafts", True, plan=plan_reject, run=run_reject),
        Tool("approve_batch", "Approve a sector batch for sending.", SectorArgs, "batches", True,
             plan=plan_approve_batch, run=run_approve_batch),  # fmt: skip
        Tool("reject_batch", "Reject a sector batch.", SectorArgs, "batches", True, plan=plan_reject_batch,
             run=run_reject_batch),  # fmt: skip
        Tool("start_sending", "Start or resume the paced sender.", NoArgs, "automation", True, plan=plan_start,
             run=run_start),  # fmt: skip
        Tool("pause_sending", "Pause the paced sender.", NoArgs, "automation", True, plan=plan_pause, run=run_pause),
        Tool("suppress", "Add leads to the suppression list: no agent contacts them again.", LeadsArgs, "leads",
             True, plan=plan_suppress, run=run_suppress),  # fmt: skip
        Tool("route_whatsapp", "Route leads to the WhatsApp Agent.", LeadsArgs, "whatsapp", True,
             plan=_plan_route("whatsapp"), run=_run_route("whatsapp")),  # fmt: skip
        Tool("create_handoff", "Hand leads to the Handoff Agent and a salesperson.", LeadsArgs, "handoff", True,
             plan=_plan_route("handoff"), run=_run_route("handoff")),  # fmt: skip
    )
}


def validate(name: str, args: dict[str, Any]) -> tuple[Tool, dict[str, Any]]:
    tool = TOOLS.get(name)
    if tool is None:
        raise Conflict(f"Unknown tool {name!r}: the chat can only use Outreach Agent tools")
    return tool, tool.params.model_validate(args or {}).model_dump(exclude_none=True)
