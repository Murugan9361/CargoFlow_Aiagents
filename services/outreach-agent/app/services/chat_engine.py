"""The Outreach Agent's chat, behind the app's standard agent chat panel (the same panel as every agent).

One message in, one reply out, through the Outreach tools only (app.services.chat_tools). The rules below pick
the tool; when the agent has a model key (its Settings, as for every agent) the model may call the same tools
through the kit's actions. Either way the choice is checked against the tool registry: an unknown tool or bad
arguments are refused.

A tool that reads runs at once and is logged as `done`. A tool that changes data is stored as `proposed` with
its plan (what will happen, to how many leads) and runs only when the person answers "confirm"; "cancel"
drops it. Every call, read or change, is a row in outreach_chat_tool_calls: the person, the tool, the
arguments, the result and when. The messages are kept in outreach_chat_threads / outreach_chat_messages.
"""

import logging
import re
from datetime import timedelta
from typing import Any

from cargoflow_shared.db import utcnow
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import chat_tools as t
from app.services.common import Conflict, NotEligible, NotFound
from app.services.runner import Runner

log_ = logging.getLogger(__name__)
EXPIRES = timedelta(minutes=15)
# The standard chat panel does not say who is signed in; its chats are the administrator's.
USER = "owner"

HELP = (
    "I work on the 11 Outreach tabs. Leads arrive only from the Research Agent after you approve them there. Try: "
    "“collect the data from research”, “draft emails”, “show drafts that need review”, "
    "“approve the school batch”, “start sending”, “pause sending”, “send status”, “suppress lead 12”, "
    "“route lead 5 to WhatsApp”, “hand off lead 7”, or “find colleges in Chennai”. Anything that changes data "
    "waits until you reply “confirm”."
)
_YES = re.compile(r"^\W*(?:yes|y|yep|confirm(?:ed)?|ok(?:ay)?|go ahead|do it|proceed|approve it)\W*$", re.I)
_NO = re.compile(r"^\W*(?:no|n|nope|cancel|don'?t|stop that|never ?mind)\W*$", re.I)


class Decision(BaseModel):
    reply: str = Field("", max_length=600)
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


# ---- rules: no model key -------------------------------------------------------------------------------------

_ID = re.compile(r"(?:#|\blead\s*(?:no\.?|number)?\s*)(\d+)\b", re.I)
_SECTOR = re.compile(r"\b(colleges?|schools?|it)\b", re.I)
_THIS = re.compile(r"\b(this|these|those|selected|them|it)\b", re.I)
_ALL = re.compile(r"\b(all|every|each)\b", re.I)
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("research_inbox", re.compile(
        r"\b(col+e?c?t\w*|chec?k|get|fetch|pull|import|load|bring|any|new|what|show|did)\b.*\b(res?[ae]+r?ch|rsearch|resarch|reserch)\b"
        r"|\b(res?[ae]+r?ch|rsearch|resarch|reserch)\b.*\b(leads?|data|inbox|arrived)\b|^\s*import\b", re.I)),
    ("open_research", re.compile(r"\bopen\b.*\bres?[ae]+r?ch\b", re.I)),
    ("show_events", re.compile(r"\bevents?\b|\bwhat happened\b|\blog\b", re.I)),
    ("pause_sending", re.compile(r"\b(pause|hold|stop)\b.*\b(send\w*|queue|emails?)\b|^\s*pause\b", re.I)),
    ("start_sending", re.compile(r"\b(start|resume|unpause|restart|continue)\b.*\b(send\w*|queue|emails?)\b", re.I)),
    ("send_status", re.compile(r"\b(send\w* status|queue|sent today|daily limit|how many (?:were |are )?sent)\b",
                               re.I)),  # fmt: skip
    ("reject_batch", re.compile(r"\breject\b.*\bbatch\b", re.I)),
    ("approve_batch", re.compile(r"\bapprove\b.*\bbatch\b", re.I)),
    ("reject_drafts", re.compile(r"\breject\b", re.I)),
    ("approve_drafts", re.compile(r"\bapprove\b", re.I)),
    ("draft_emails", re.compile(r"\b(draft|write|generate)\b(?!s\b.*\b(show|list|need))", re.I)),
    ("suppress", re.compile(r"\b(suppress|unsubscribe|opt[ -]?out|do not (?:contact|email)|block)\b", re.I)),
    ("route_whatsapp", re.compile(r"\bwhats ?app\b", re.I)),
    ("create_handoff", re.compile(r"\bhand ?(?:off|over)\b|\bsales ?(?:person|team|rep)\b", re.I)),
    ("list_drafts", re.compile(r"\bdrafts?\b", re.I)),
    ("batch_summary", re.compile(r"\bbatch(?:es)?\b", re.I)),
)
_SEARCH = re.compile(r"\b(show|list|find|search|filter|which|who|leads?|how many)\b", re.I)
_STOP_WORDS = re.compile(
    r"\b(show|list|find|search|filter|me|all|the|leads?|in|on|tab|which|who|are|is|with|from|for|of|a|an|"
    r"how|many|please|any|that|there|do|we|have|our|what|lead|details?|open)\b",
    re.I,
)


def _sector(text: str, ctx: t.Context) -> str | None:
    if match := _SECTOR.search(text):
        word = match.group(1).lower()
        return "IT" if word == "it" else word.rstrip("s").title()
    return None


def _tab_in(text: str) -> str | None:
    low = text.lower()
    for tab, label in t.TAB_LABEL.items():
        if re.search(rf"\b{re.escape(label.lower())}\b", low) or re.search(rf"\b{re.escape(tab)}\b", low):
            return tab
    return None


_VERBS = re.compile(
    r"\b(suppress|unsubscribe|opt[ -]?out|do not|contact|email|block|route|move|send|pass|hand ?(?:off|over)|to|"
    r"whats ?app|sales ?(?:person|team|rep)|the|a|an|please|lead|leads|draft|drafts|write|generate|emails?|for|"
    r"approve|reject|and|agent|tab|of|at|from)\b",
    re.I,
)


def _name_in(text: str) -> list[str]:
    """What is left of "hand off Acme Logistics" once the verbs are gone: a name to look up."""
    rest = re.sub(r"[^\w&.\- ]", " ", _VERBS.sub(" ", _ID.sub(" ", text)))
    rest = " ".join(w for w in rest.split() if len(w) > 1)
    return [rest] if rest else []


def rules(text: str, ctx: t.Context) -> Decision:
    q = text.strip()
    ids = [int(x) for x in _ID.findall(q)]
    lead_ids = ids or (ctx.lead_ids if _THIS.search(q) or not _ALL.search(q) else [])
    for name, pattern in RULES:
        if not pattern.search(q):
            continue
        if name == "route_whatsapp" and not re.search(r"\b(route|move|send|hand|pass|to)\b", q, re.I):
            break  # "show the WhatsApp tab" is a search, not a routing request
        args: dict[str, Any] = {}
        if name == "open_research":
            return Decision(reply="Open the Research Agent from the Agents menu (/agents/research), approve the rows "
                                  "you want, and they arrive here. Nothing can be added by hand.")
        if name in ("suppress", "route_whatsapp", "create_handoff"):
            names = [] if ids or _THIS.search(q) else _name_in(q)
            args.update({"names": names} if names else {"lead_ids": lead_ids})
        elif name in ("approve_drafts", "reject_drafts"):
            if ids:
                args["lead_ids"] = ids
            elif not _ALL.search(q):
                args["email_ids"], args["lead_ids"] = ctx.email_ids, ctx.lead_ids if not ctx.email_ids else []
            else:
                args["email_ids"] = []  # "approve all": every waiting draft is planned below
        elif name in ("approve_batch", "reject_batch", "batch_summary"):
            args["sector"] = _sector(q, ctx) or (ctx.sector if _THIS.search(q) or name != "batch_summary" else None)
        elif name == "draft_emails":
            args["lead_ids"] = ids or (ctx.lead_ids if _THIS.search(q) else None)
            if not args["lead_ids"] and not _ALL.search(q) and (names := _name_in(q)):
                args = {"names": names}
        elif name == "list_drafts":
            args["status"] = "needs_review" if re.search(r"review|problem|fail", q, re.I) else "waiting"
            args["sector"] = _sector(q, ctx)
        if name in ("approve_drafts", "reject_drafts") and _ALL.search(q) and not ids:
            args = {"all": True}
        return Decision(tool=name, args=args)
    if ids and len(ids) == 1 and re.search(r"\b(show|open|details?|about|who is|tell)\b", q, re.I):
        return Decision(tool="show_lead", args={"lead_id": ids[0]})
    if _SEARCH.search(q) or _tab_in(q):
        words = _STOP_WORDS.sub(" ", _SECTOR.sub(" ", q))
        tab = _tab_in(q)
        if tab:
            words = re.sub(re.escape(t.TAB_LABEL[tab]), " ", words, flags=re.I)
        words = re.sub(r"[^\w@.\- ]", " ", words)
        query = " ".join(w for w in words.split() if len(w) > 1) or None
        return Decision(tool="search_leads", args={"query": query, "tab": tab, "sector": _sector(q, ctx)})
    return Decision(reply=HELP)


# ---- the conversation ---------------------------------------------------------------------------------------


def _thread(session: Session, user: str) -> m.OutreachChat:
    """The person's chat: the latest one, or a new one."""
    row = session.scalar(
        select(m.OutreachChat).where(m.OutreachChat.user == user).order_by(m.OutreachChat.updated_at.desc())
    )
    if row is None:
        row = m.OutreachChat(user=user, title="Outreach chat")
        session.add(row)
        session.flush()
    return row


def _all_waiting(session: Session) -> list[int]:
    return [d["id"] for d in t._drafts(session, "waiting", None)]


def _save(session: Session, thread: m.OutreachChat, role: str, text: str, cards: list[dict[str, Any]]) -> None:
    thread.messages.append(m.OutreachChatMessage(role=role, text=text, context={}, cards=cards))
    thread.updated_at = utcnow()


def respond(runner: Runner, text: str, user: str = USER) -> tuple[str, list[dict[str, Any]]]:
    """A question or a request. Reads answer now; a change is planned and waits for "confirm"."""
    with Session(runner.engine) as session:
        thread = _thread(session, user)
        _save(session, thread, "user", text, [])
        decision = rules(text, t.Context())
        reply, cards = (decision.reply or HELP), []
        if decision.tool:
            reply, cards = _use(session, runner, thread, user, decision, t.Context())
        _save(session, thread, "assistant", reply, cards)
        session.commit()
        return reply, cards


DEFAULT_BUTTONS = ("Collect the data from research", "Show events")


def suggestions(runner: Runner) -> list[str]:
    """2 to 4 next steps chosen from the real state: what has arrived, what waits for a draft or an approval."""
    from app.services import operations

    with Session(runner.engine) as session:
        box = operations.research_inbox(session, runner)
        waiting = session.scalar(
            select(func.count()).select_from(m.Email).where(m.Email.status == m.EmailStatus.PENDING_APPROVAL)
        ) or 0
    out: list[str] = []
    if not box["leads"]:
        out += ["Collect the data from research", "Open the Research Agent", "Show events"]
    else:
        if box["undrafted"]:
            out.append("Draft emails")
        if waiting:
            out += ["Show drafts that need review", "Show the batches"]
        out += ["Collect the data from research", "Send status", "Show events"]
    seen: list[str] = []
    for label in out:
        if label not in seen:
            seen.append(label)
    return seen[:4] if len(seen) >= 2 else [*seen, "Show events"][:4]


def is_yes(text: str) -> bool:
    return bool(_YES.match(text))


def is_no(text: str) -> bool:
    return bool(_NO.match(text))


def _latest_proposal(session: Session, user: str) -> m.OutreachChatCall | None:
    return session.scalar(
        select(m.OutreachChatCall)
        .where(m.OutreachChatCall.user == user, m.OutreachChatCall.status == "proposed")
        .order_by(m.OutreachChatCall.created_at.desc())
    )


def _card(call: m.OutreachChatCall) -> dict[str, Any]:
    """The confirmation card of a proposed change, or its outcome once decided."""
    p = call.preview
    return {
        "kind": "confirm",
        "call_id": call.id,
        "tool": call.tool,
        "status": call.status,
        "title": p.get("title"),
        "what": p.get("what"),
        "count": p.get("count"),
        "open": call.result.get("open") or p.get("open"),
        "message": call.result.get("message"),
        "ok": call.result.get("ok"),
    }


def _use(session: Session, runner: Runner, thread: m.OutreachChat, user: str, decision: Decision,
         ctx: t.Context) -> tuple[str, list[dict[str, Any]]]:  # fmt: skip
    raw = dict(decision.args or {})
    want_all = raw.pop("all", False)
    try:
        tool, args = t.validate(decision.tool or "", raw)
    except Conflict as exc:
        return str(exc), []
    except ValueError as exc:
        return f"I could not use {decision.tool}: {exc}", []
    call = m.OutreachChatCall(thread_id=thread.id, user=user, tool=tool.name, args=args, preview={}, result={},
                              status="started")  # fmt: skip
    session.add(call)
    try:
        if not tool.writes and tool.read is not None:
            text, card = tool.read(session, runner, args, ctx)
            call.status, call.result, call.finished_at = "done", {"ok": True, "message": text}, utcnow()
            return (decision.reply + " " + text).strip(), [card]
        assert tool.plan is not None
        if want_all and tool.name in ("approve_drafts", "reject_drafts"):
            args["email_ids"] = _all_waiting(session)
        plan = tool.plan(session, runner, args, ctx)
    except t.Nothing as exc:
        call.status, call.result, call.finished_at = "nothing", {"ok": False, "message": str(exc)}, utcnow()
        return str(exc), []
    except (Conflict, NotFound, NotEligible) as exc:
        call.status, call.result, call.finished_at = "failed", {"ok": False, "message": str(exc)}, utcnow()
        return str(exc), []
    call.args = plan.args
    call.status = "proposed"
    call.preview = {"title": plan.title, "what": plan.what, "count": plan.count, "open": plan.open}
    session.flush()
    affects = f" It affects {t._plural(plan.count, 'lead')}." if plan.count else ""
    return f"{plan.title}?{affects} Reply “confirm” to run it, or “cancel”.", [_card(call)]


def _call(session: Session, user: str, call_id: str) -> m.OutreachChatCall:
    call = session.get(m.OutreachChatCall, call_id, with_for_update=True)
    if call is None or call.user != user:
        raise NotFound("This action was not found")
    if call.status != "proposed":
        raise Conflict(f"This action is already {call.status}")
    if call.created_at + EXPIRES < utcnow():
        call.status, call.decided_at = "expired", utcnow()
        session.commit()
        raise Conflict("This confirmation expired after 15 minutes; ask again")
    return call


async def confirm_latest(runner: Runner, actor: str, user: str = USER) -> str:
    """Runs the person's latest proposed change, once. A second "confirm" finds nothing to run."""
    with Session(runner.engine) as session:
        latest = _latest_proposal(session, user)
        if latest is None:
            return "There is nothing waiting for your confirm. Ask for the change again."
        try:
            call = _call(session, user, latest.id)
        except Conflict as exc:
            return str(exc)
        call.status, call.decided_at = "running", utcnow()
        session.commit()
        call_id, tool, args = call.id, t.TOOLS[call.tool], dict(call.args)
    assert tool.run is not None
    try:
        ok, message, target = await tool.run(runner, actor, args)
    except (Conflict, NotFound, NotEligible, ValueError) as exc:
        ok, message, target = False, str(exc), None
    except Exception as exc:  # noqa: BLE001 - the reply says it failed; the log has the details
        log_.exception("chat action failed")
        ok, message, target = False, f"It failed ({type(exc).__name__}); nothing else was changed.", None
    if ok and target:
        message += f" See the {target['label']} tab."
    with Session(runner.engine) as session:
        call = session.get_one(m.OutreachChatCall, call_id)
        call.status = "done" if ok else "failed"
        call.result = {"ok": ok, "message": message, "open": target}
        call.finished_at = utcnow()
        _save(session, _thread(session, user), "assistant", message, [_card(call)])
        session.commit()
    return message


def cancel_latest(runner: Runner, user: str = USER) -> str:
    with Session(runner.engine) as session:
        latest = _latest_proposal(session, user)
        if latest is None:
            return "There is nothing waiting to cancel."
        latest.status, latest.decided_at = "cancelled", utcnow()
        latest.result = {"ok": False, "message": "Cancelled: nothing was changed."}
        _save(session, _thread(session, user), "assistant", "Cancelled: nothing was changed.", [_card(latest)])
        session.commit()
        return f"Cancelled “{latest.preview.get('title')}”: nothing was changed."


# ---- cards in the standard chat panel ----------------------------------------------------------------------


def _s(v: Any) -> str:
    return "-" if v is None or v == "" else str(v)


def panel_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The standard panel draws text, list, table and draft cards: each Outreach card becomes one of those."""
    out: list[dict[str, Any]] = []
    for c in cards:
        where = f"In the {c['open']['label']} tab." if c.get("open") else None
        kind = c["kind"]
        if kind == "confirm":
            body = f"{c.get('what') or ''} Affects {c.get('count') or 0}. Reply “confirm” to run it, or “cancel”."
            out.append({"kind": "text", "title": f"Waiting for your confirm: {c.get('title')}", "body": body})
        elif kind == "leads":
            items = [
                {"Lead": _s(r["organisation"]), "Sector": _s(r["sector"]), "City": _s(r["city"]),
                 "Stage": t.TAB_LABEL.get(r["stage"], _s(r["stage"])), "Customer": _s(r["customer"])}
                for r in c.get("rows", [])
            ]  # fmt: skip
            more = c.get("total", 0) - len(items)
            body = " ".join(x for x in (f"and {more} more." if more > 0 else None, where) if x) or None
            title = f"{c['title']} ({c.get('total', 0)})"
            out.append({"kind": "table", "title": title, "body": body, "items": items})
        elif kind == "lead":
            items = [{k: _s(v)} for k, v in (c.get("facts") or {}).items()]
            out.append({"kind": "list", "title": c["title"], "body": where, "items": items})
        elif kind == "drafts":
            rows = c.get("rows", [])
            items = [
                {"Lead": _s(r["organisation"]), "Subject": _s(r["subject"]), "Words": _s(r["words"]),
                 "Check": "needs review" if r["check"] == "needs_review" else "passed"}
                for r in rows
            ]  # fmt: skip
            title = f"{c['title']} ({c.get('total', 0)})"
            out.append({"kind": "table", "title": title, "body": where, "items": items})
            for r in rows[:3]:
                title = f"{_s(r['organisation'])}: {_s(r['subject'])}"
                out.append({"kind": "draft", "title": title, "body": r["body"]})
        elif kind == "batches":
            items = [
                {"Batch": _s(r["sector"]), "Waiting": _s(r["waiting"]), "Approved": _s(r["approved"]),
                 "To fix": _s(r["needs_review"])}
                for r in c.get("rows", [])
            ]  # fmt: skip
            out.append({"kind": "table", "title": c["title"], "body": where, "items": items})
        elif kind in ("send", "research", "events"):
            items = [{k: _s(v)} for k, v in (c.get("facts") or {}).items()]
            out.append({"kind": "list", "title": c["title"], "body": where, "items": items})
    return out
