"""The seventeen tools of the chat. The model may ask for any of them and the fixed rules may call them; only CODE runs
them. Every tool reads or changes the real run and answers in words built from the database, so no number, row or
status in a reply is ever the model's. Every call, its arguments and its result are written to the audit log.
"""

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import ActionError, current_chat_session

from app import actor, geo, places, policy
from app import models as m
from app import workflow
from app.intent import NOTHING_WAITING, Decision
from app.services import contact_table, gate, known, progress, review
from app.workflow import S, plural


def _tool(name: str, description: str, **props: Any) -> dict[str, Any]:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "additionalProperties": False}}


_INT = {"type": "integer"}
_ROWS = {"type": "array", "items": _INT, "description": "Row numbers from the Review table, counted from 1."}

DEFINITIONS: list[dict[str, Any]] = [
    _tool("start_research",
          "Start a NEW search for organisations of any kind, anywhere in the world. Only when the owner's latest message "
          "asks to find or list a kind of organisation. Pass only what the owner wrote: never add a place, a number or a "
          "ranking the owner did not ask for. Never for verify, review or approve messages.",
          type={"type": "string", "description": "Kind of organisation in English, plural, such as hospitals."},
          type_as_typed={"type": "string", "description": "The owner's own word(s) for the kind, when not written in English."},
          city={"type": "string", "description": "The city, district, region or country, exactly as the owner wrote it."},
          area={"type": "string", "description": "A neighbourhood or landmark, or the X of 'near X', as the owner wrote it."},
          country={"type": "string", "description": "The country, when the owner named one."},
          world={"type": "boolean", "description": "True when the owner asked for the whole world."},
          count=_INT,
          ranking={"type": "string", "enum": ["top", "best", "largest", "leading"]},
          language={"type": "string", "description": "ISO 639-1 code of the language the owner wrote in."},
          exclude={"type": "array", "items": {"type": "string"}}, websites={"type": "array", "items": {"type": "string"}},
          require={"type": "array", "items": {"type": "string", "enum": ["website", "email", "phone"]}}),
    _tool("answer_question",
          "Answer a factual research question about organisations, markets or public facts from web pages fetched now, "
          "with the sources. Use for a plain question that does not ask for a list of contacts. Never answer such a "
          "question from memory. The service passes the owner's own words: give no arguments."),
    _tool("run_stage",
          "Run a stage of the workflow on the CURRENT run: verify (check websites that could not be opened), discover "
          "(look for more), review (summarise what is ready) or next (the next step). Never starts a new search.",
          stage={"type": "string", "enum": ["discover", "verify", "review", "next"]}),
    _tool("show_run",
          "Say where the current run is (or the run with run_id): progress while it runs, the funnel and what happens "
          "next. Use for questions about how a search went.", run_id=_INT),
    _tool("show_rows",
          "List organisations of the current run: what=candidates (every website Discover offered), contacts (rows with "
          "an email or phone), sent (already with the Outreach Agent) or all.",
          what={"type": "string", "enum": ["all", "candidates", "contacts", "sent"]}),
    _tool("show_contacts",
          "Show the contact table of the current run: the Verified organisations with their email, phone and the page each was "
          "read from, exactly as stored. Use when the owner asks for the original emails, phone or WhatsApp numbers or contacts. "
          "Give no arguments. Never write the values yourself."),
    _tool("show_ready",
          "List the Verified organisations of the current run that are ready to send and still wait for the owner's approval."),
    _tool("widen_area",
          "Repeat the current search somewhere else on a new run: nearby areas, the whole city, or one named place.",
          mode={"type": "string", "enum": ["nearby", "city", "place"]}, area={"type": "string"}),
    _tool("change_count",
          "Look for more organisations on the current run, up to the new total count. Nothing is removed.",
          count=_INT),
    _tool("reverify",
          "Read websites again for fresh contact details: scope=no_contact (rows without email or phone) or known "
          "(organisations an earlier run already saved). Sends nothing.",
          scope={"type": "string", "enum": ["no_contact", "known"]}),
    _tool("approve",
          "Approve and send Verified rows to the Outreach Agent. Only when the owner's own words say approve or send. "
          "Unverified rows can never be sent. Without the owner's clear words this only shows the approval card.",
          rows=_ROWS, all={"type": "boolean"}),
    _tool("reject", "Reject rows so they are never sent. Only when the owner asked to reject or remove them.",
          rows=_ROWS, all={"type": "boolean"}),
    _tool("send_to_outreach",
          "Show the approval card for the ready leads. Nothing is sent by this tool: the owner must still click "
          "Approve and send or say approve."),
    _tool("cancel", "Cancel the current run so nothing from it can be sent. Only when the owner asked to cancel or stop it."),
    _tool("list_history", "List the owner's most recent searches, newest first, so the owner can open one of them again or compare them."),
    _tool("explain",
          "Explain a stage (discover, verify, review, outreach) or the funnel using the current run's real numbers. "
          "topic=why_none explains why nothing is verified, topic=funnel where the websites went, topic=capabilities.",
          topic={"type": "string", "enum": ["why_none", "funnel", "capabilities"]},
          stage={"type": "string", "enum": ["discover", "verify", "review", "outreach"]}),
    _tool("show_known",
          "List organisations this search matched that an earlier run already saved, with where each one is now."),
    _tool("resend_request",
          "Ask the owner whether leads that already went to the Outreach Agent should be sent again. Only brings up the "
          "question: nothing is sent until the owner clicks Yes, send again."),
]
NAMES = [d["name"] for d in DEFINITIONS]
# What the model may pass. Code-only keys (answer, confirm, order, again...) are never taken from it.
MODEL_KEYS = {d["name"]: set(d["parameters"]["properties"]) for d in DEFINITIONS}
SEARCH_VERB = re.compile(r"\b(find|search|look(?:ing)? for|list|collect|gather|get me|fetch|need|want)\b", re.I)
_DIGITS = re.compile(r"\d")
SAY_APPROVE = re.compile(r"\b(approve|approved|send|push|forward)\b", re.I)
SAY_REJECT = re.compile(r"\b(reject|remove|delete|drop|skip|exclude|discard)\b", re.I)
SAY_CANCEL = re.compile(r"\b(cancel|stop|abort|discard)\b", re.I)


@dataclass
class Ctx:
    sid: str | None
    run_id: int | None
    said: str
    last: dict[str, Any] = field(default_factory=dict)
    by: str = "code"
    noted: bool = False  # the default-count note was already said in this chat


@dataclass
class Out:
    text: str
    ok: bool = True
    run_id: int | None = None
    no_run: bool = False
    stage: str | None = None
    focus: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    buttons: list[dict[str, str]] | None = None
    payload: dict[str, Any] | None = None  # a complete payload (from the approval code), used as it is
    data: dict[str, Any] = field(default_factory=dict)  # what the model is shown
    changed: str | None = None  # the kind of change, for the action event
    result: dict[str, Any] = field(default_factory=dict)  # what the audit log keeps
    refused: bool = False


class Refused(Exception):
    pass


def _kit() -> Any:
    from app.kit import kit

    return kit


def _runner() -> Any:
    from app.main import runner

    return runner


# ---- cleaning what the model asked for -------------------------------------------------------------------------------

def clean(name: str, args: dict[str, Any] | None, ctx: Ctx) -> dict[str, Any]:
    """The arguments a model may pass, checked. Raises Refused with a sentence the model reads."""
    if name not in NAMES:
        raise Refused(f"There is no tool called {name[:40]!r}. The tools are: {', '.join(NAMES)}.")
    if args is None:
        raise Refused("The arguments were not valid JSON, so nothing ran. Call the tool again with a JSON object.")
    out = {k: v for k, v in args.items() if k in MODEL_KEYS[name]}
    props = next(d for d in DEFINITIONS if d["name"] == name)["parameters"]["properties"]
    for key, value in list(out.items()):
        kind = props[key].get("type")
        enum = props[key].get("enum")
        if key == "rows":
            if value == "all":
                out.pop("rows")
                out["all"] = True
            elif not (isinstance(value, list) and all(isinstance(n, int) and not isinstance(n, bool) for n in value)):
                raise Refused("rows must be a list of row numbers, for example [1, 3].")
        elif kind == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            raise Refused(f"{key} must be a whole number.")
        elif kind == "string" and not isinstance(value, str):
            raise Refused(f"{key} must be text.")
        elif kind == "boolean" and not isinstance(value, bool):
            raise Refused(f"{key} must be true or false.")
        elif kind == "array" and key != "rows" and not isinstance(value, list):
            raise Refused(f"{key} must be a list.")
        if enum and value not in enum and kind == "string":
            raise Refused(f"{key} must be one of: {', '.join(enum)}.")
    said = ctx.said
    if name == "start_research":
        typed = lambda v: isinstance(v, str) and v.strip() and v.strip().casefold() in said.casefold()  # noqa: E731
        placed = any(typed(out.get(k)) for k in ("city", "area", "country"))
        # A search is started only for a message that asks for one: a search verb, the kind in the owner's own
        # words, or a place the owner typed (in any language).
        if not (typed(out.get("type")) or typed(out.get("type_as_typed")) or SEARCH_VERB.search(said) or placed):
            raise Refused("The owner's latest message did not ask for a new search, so nothing was started. For verify, "
                          "review or approve messages use run_stage, show_run or approve.")
        if refusal := policy.check(said):
            raise Refused(refusal.text)
        for key in ("city", "area", "country", "type_as_typed"):
            if key in out and not typed(out[key]):
                out.pop(key)  # a place or a word the owner did not type is not used
        if "count" in out and not re.search(rf"\b{out['count']}\b", said.replace(",", "")) and _DIGITS.search(said):
            out.pop("count")  # the owner typed another number: the model's is not used
    if name == "answer_question":
        if refusal := policy.check(said):
            raise Refused(refusal.text)
        out = {"question": said}  # always the owner's own words
    if name == "change_count" and not re.search(rf"\b{out.get('count')}\b", said):
        raise Refused("The owner did not type that number, so the count was not changed.")
    if name == "reject" and not SAY_REJECT.search(said):
        raise Refused("The owner did not ask to reject anything.")
    if name == "cancel" and not SAY_CANCEL.search(said):
        raise Refused("The owner did not ask to cancel or stop.")
    return out


# ---- reading the database --------------------------------------------------------------------------------------------

def running_run(s: Session) -> m.ResearchRun | None:
    return s.scalar(select(m.ResearchRun).where(m.ResearchRun.status == "running").limit(1))


def _busy(s: Session) -> dict[str, Any] | None:
    run = running_run(s)
    if run is None:
        return None
    line = (progress.snapshot(s, run).get("progress") or {}).get("text")
    return {"run_id": run.id, "line": line}


def _busy_out(busy: dict[str, Any], state: workflow.State | None) -> Out:
    line = f" ({busy['line']})" if busy.get("line") else ""
    text = (f"A search is already running on run {busy['run_id']}{line}. I will tell you when it finishes. "
            "Nothing is sent without your approval.")
    return Out(text, run_id=busy["run_id"], stage="discover", extra={}, refused=False)


async def _state(run_id: int | None, focus: str = "") -> workflow.State | None:
    if run_id is None:
        return None

    def read(s: Session) -> workflow.State | None:
        run = s.get(m.ResearchRun, run_id)
        return workflow.state_of(s, run, focus) if run else None

    return await _kit().db(read)


def _no_run(s: Session) -> Out:
    runs = workflow.last_runs(s, 2)
    if not runs:
        return Out(workflow.status_text(None), no_run=True, buttons=list(workflow.NO_RUN))
    buttons = [S(workflow.history_label(r)) for r in runs] + [S(workflow.WHAT_CAN_YOU_DO)]
    return Out("There is no active run. You can open one of your last searches or start a new one.", no_run=True, buttons=buttons[:4])


def _nothing_waiting(text: str = NOTHING_WAITING) -> Out:
    return Out(text, no_run=True, buttons=list(workflow.NO_RUN))


def _items_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    def tag(r: dict[str, Any]) -> str:
        if r["handoff"] in ("sent", "pending_delivery"):
            return "sent to the Outreach Agent"
        if r["decision"] == review.REJECTED:
            return "rejected"
        return "Verified" if r["approvable"] else "Unverified"

    return [{"name": r["name"], "tag": tag(r),
             "detail": ", ".join(x for x in (r["email"], r["phone"]) if x) or "no public email or phone"} for r in rows]


def _named(r: dict[str, Any]) -> str:
    return f"{r['number']}. {r['name']}" + (f" ({', '.join(x for x in (r['email'], r['phone']) if x)})" if r["email"] or r["phone"] else "")


def funnel_text(f: dict[str, Any]) -> str:
    found = f["discovered"]
    text = f"Discover found {plural(found, 'website')}."
    at_discover = [d for d in f["drops"] if d["stage"] == "discover"]
    if at_discover:
        parts = [f"{d['n']} were directories, news or social sites" if d["reason"].startswith("not an organisation's own website")
                 else f"{d['n']} {d['reason']}" for d in at_discover[:3]]
        text += " " + "; ".join(parts) + "."
    into = found - f["dropped_discover"]
    text += f" {into} went to Verify and {f['confirmed']} passed."
    at_verify = [d for d in f["drops"] if d["stage"] == "verify"][:3]
    if at_verify:
        text += " Dropped in Verify: " + "; ".join(f"{d['n']} {d['reason']}" for d in at_verify) + "."
    if f["saved"]:
        text += f" {f['saved']} {'is' if f['saved'] == 1 else 'are'} saved for review."
    return text


STAGE_WORDS = {
    "discover": "Discover is the first step: it searches the web for websites of the kind of organisation you asked for.",
    "verify": "Verify is the second step: it opens each organisation's own website and reads its name, address, email and phone.",
    "review": "Review is the third step: it shows what passed so you can approve, reject or leave each one.",
    "outreach": "Outreach is the last step: only organisations you approved are passed to the Outreach Agent, which does the contacting.",
}


# ---- the tools -------------------------------------------------------------------------------------------------------

def _web() -> Any:
    return _runner().settings.web


async def start_research(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    from app.brief import usual_category

    order: dict[str, Any] = dict(args.get("order") or {})
    if order.get("what"):
        order["what"] = usual_category(order["what"])
    state = await _state(ctx.run_id)
    if args.get("type"):
        order["what"] = usual_category(args["type"])
    for src, dst in (("city", "city"), ("area", "area"), ("count", "limit"), ("exclude", "exclude"), ("websites", "websites"),
                     ("require", "require"), ("ranking", "ranking"), ("world", "world")):
        if args.get(src):
            order[dst] = args[src]
    if args.get("country") and (code := geo.country_code(str(args["country"]), typos=True)):
        order["country"] = code
        order.setdefault("city", geo.country_name(code))
    if args.get("type_as_typed"):  # the owner's own word for the kind: searched as well, and matched on local websites
        own = " ".join(str(args["type_as_typed"]).split()).casefold()
        if own and own != order.get("what"):
            order["local_terms"] = list(dict.fromkeys([*order.get("local_terms", []), own]))[:8]
    if isinstance(args.get("language"), str) and re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z]{2,4})?", args["language"].strip()):
        order["language"] = args["language"].strip().lower()
    if args.get("keep_place") or args.get("again"):
        if state is None:
            return await kit.db(_no_run)
        q = await kit.db(lambda s: dict((s.get(m.ResearchRun, state.run_id).query or {})))
        place = ("city", "area", "also_areas", "country", "region", "world", "centre", "radius_km")
        keep = place if args.get("keep_place") else ("what", "limit", "exclude", "websites", "require", "ranking", "local_terms", *place)
        order |= {k: q[k] for k in keep if q.get(k)}
    from app.brief import tidy_place

    filters = list(order.get("require") or [])
    for key in ("city", "area"):  # "Tamilnadu With Contact" is the place "Tamilnadu" and the filter "contact"
        if order.get(key):
            order[key], found = tidy_place(str(order[key]))
            filters += found
    if filters:
        order["require"] = list(dict.fromkeys(filters))
    if refusal := policy.check(" ".join(str(order.get(k) or "") for k in ("what", "area", "city"))):
        return refused(ctx, refusal)
    busy = await kit.db(_busy)
    if busy and (order.get("what") or args.get("answer")):
        return _busy_out(busy, state)
    note = None
    if order.get("what") and not args.get("settled"):
        # The place is looked up once: its country and region, the centre of "near X", and whether the name
        # belongs to several places. Only that last case asks, and only once.
        settled = await places.settle(order, _runner().geocoder(), radius=_web().near_radius_km, ask=not args.get("asked_place"))
        if settled.get("question"):
            options = settled["options"]
            ask = {"kind": "place", "order": order, "options": options}
            return Out(settled["question"], no_run=True, buttons=[S(o["label"]) for o in options] + [S(workflow.NEVER_MIND)],
                       extra={"ask": ask, "request": workflow.draft(order, "needs_place", settled["question"])},
                       result={"asked": "place", "options": [o["label"] for o in options]})
        order, note = settled["order"], settled.get("note")
    reply = kit.order_reply(order, note=not ctx.noted) if _takes_note(kit) else kit.order_reply(order)
    action = reply.get("action")
    if action is None:
        return await _asking(ctx, order, reply["summary"])
    return await _launch(ctx, action["args"], reply["summary"] + (f" {note}" if note else ""))


def refused(ctx: Ctx, refusal: policy.Refusal) -> Out:
    """A request this service does not take: said shortly, with what it can do instead. Nothing is searched."""
    return Out(refusal.text, ok=False, no_run=True, refused=False, buttons=list(workflow.REFUSED),
               extra={"refused": refusal.kind}, result={"refused": refusal.kind})


def _takes_note(kit: Any) -> bool:
    try:
        return "note" in kit.order_reply.__code__.co_varnames
    except AttributeError:
        return False


async def _asking(ctx: Ctx, order: dict[str, Any], text: str) -> Out:
    """One short question about what is missing. The left panel shows the request being drafted, never an older run."""
    missing = "what" if not order.get("what") else "city"
    ask = {"kind": "order", "order": order, "missing": missing}
    if missing == "city" and not order.get("area"):
        buttons = [S(workflow.WORLDWIDE), S(workflow.NEVER_MIND)]
    else:
        buttons = [S(workflow.WHAT_CAN_YOU_DO), S(workflow.NEVER_MIND)]
    return Out(text, no_run=True, extra={"ask": ask, "request": workflow.draft(order, f"needs_{'kind' if missing == 'what' else 'place'}", text)},
               buttons=buttons, result={"asked": missing})


async def _launch(ctx: Ctx, args: dict[str, Any], text: str) -> Out:
    from app.kit import start_run

    token = current_chat_session.set(ctx.sid)
    try:
        done = await start_run(args)
    except ActionError as exc:
        # It did not start: the panel shows this request and why, not whichever run came before it.
        return Out(str(exc), ok=False, no_run=True, buttons=list(workflow.NO_RUN), result={"error": str(exc)[:200]},
                   extra={"request": workflow.draft(args, "not_started", str(exc))})
    finally:
        current_chat_session.reset(token)
    return Out(text, run_id=done["run_id"], stage="discover", changed="start_run",
               result={"started": done["run_id"], "args": {k: v for k, v in args.items() if v}})


async def run_stage(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    stage = args.get("stage") or "next"
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    r = f"run {state.run_id}"
    if state.status == "running" or state.flow == gate.COLLECTING:
        busy = await kit.db(_busy)
        return _busy_out(busy or {"run_id": state.run_id}, state)
    if stage == "next":
        if state.flow == gate.AWAITING and state.ready:
            return await approve_card(ctx, {})
        if state.retryable:
            return await run_stage(ctx, {"stage": "verify"})
        return Out(workflow.status_text(state), run_id=state.run_id)
    if stage == "review":
        unv = state.rows - state.ready - state.sent
        verified = f"{state.ready} {'is' if state.ready == 1 else 'are'} Verified" if state.ready else "None is Verified"
        text = (f"Review for {r}: {verified}" + (" and ready for your approval" if state.ready else "")
                + f". {unv} {'is' if unv == 1 else 'are'} Unverified and cannot be sent." * (1 if unv > 0 else 0)
                + (" Nothing has been sent." if not state.sent else f" {state.sent} already went to the Outreach Agent."))
        return Out(text, run_id=state.run_id, stage="review", data={"ready": state.ready})
    if stage == "verify":
        count = await kit.db(lambda s: len(_retry(s, state.run_id, "verify")))
        if not count:
            tail = f" {state.ready} ready for your approval." if state.ready else " Nothing is ready to approve yet."
            return Out(f"Verify finished on {r}: nothing needed checking.{tail}" + (" Nothing has been sent." if not state.sent else ""),
                       run_id=state.run_id, stage="verify", focus="verify")
        return await _pass(ctx, state.run_id, "verify", {}, f"Running Verify again on {r}: {plural(count, 'website')} to check.")
    # discover: look for more, up to the count asked for
    want = state.count or progress.DEFAULT_COUNT
    if state.rows >= want:
        return Out(f"Run {state.run_id} already has {state.rows} of the {want} you asked for. Say a higher number, for example "
                   f"change the count to {min(want + 5, _web().max_per_run)}, to look for more.", run_id=state.run_id)
    return await _pass(ctx, state.run_id, "more", {"limit": want},
                       f"Running Discover again on {r}: looking for {want - state.rows} more.")


def _retry(s: Session, run_id: int, mode: str) -> list[Any]:
    from app.services import web_pipeline

    return web_pipeline.retry_rows(s, run_id, mode)


async def _pass(ctx: Ctx, run_id: int, mode: str, extra: dict[str, Any], text: str) -> Out:
    from app.services.runner import AgentOff, CannotRepeat, RunInProgress

    try:
        await _runner().start_pass(run_id, mode, chat_session=ctx.sid, **extra)
    except RunInProgress:
        busy = await _kit().db(_busy)
        return _busy_out(busy or {"run_id": run_id}, None)
    except (CannotRepeat, LookupError) as exc:
        return Out(str(exc), ok=False, run_id=run_id)
    except AgentOff:
        return Out("The Research Agent is switched off. Turn it on from the Agents page.", ok=False, run_id=run_id)
    return Out(text, run_id=run_id, stage="discover" if mode == "more" else "verify", changed="use_tool",
               result={"pass": mode, "run_id": run_id})


async def show_run(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    run_id = args.get("run_id") or ctx.run_id
    if run_id is None:
        return await kit.db(_no_run)

    def read(s: Session) -> dict[str, Any] | None:
        run = s.get(m.ResearchRun, run_id)
        if run is None:
            return None
        state = workflow.state_of(s, run)
        snap = progress.snapshot(s, run)
        return {"state": state, "funnel": snap["funnel"], "line": (snap.get("progress") or {}).get("text"),
                "gate": snap["gate"], "query": snap["query"], "counts": snap["counts"]}

    seen = await kit.db(read)
    if seen is None:
        return Out(f"There is no run {run_id}.", ok=False)
    state = seen["state"]
    if seen["line"]:
        text = f"Run {run_id} is still going. {seen['line']}. Nothing is sent without your approval."
    else:
        text = workflow.status_text(state)
    data = {"run": {"id": run_id, "query": seen["query"], "state": state.flow, "status": state.status, "ready": state.ready,
                    "rows": state.rows, "sent": state.sent}, "funnel": seen["funnel"]}
    return Out(text, run_id=run_id, data=data)


async def show_rows(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    what = args.get("what") or "all"
    if ctx.run_id is None:
        return await kit.db(_no_run)
    run_id = ctx.run_id

    def read(s: Session) -> dict[str, Any]:
        rows = gate.numbered(s, run_id)
        cands = list(s.scalars(select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run_id).order_by(m.ResearchCandidate.id)))
        return {"rows": rows, "cands": [(c.name or c.domain or c.url or "website", c.drop_reason if c.status == "dropped" else
                                         ("saved" if c.status == "saved" else "still being checked"), c.url or "") for c in cands]}

    seen = await kit.db(read)
    rows = seen["rows"]
    if what == "candidates":
        items = [{"name": n, "tag": t, "detail": u} for n, t, u in seen["cands"][:30]]
        saved = sum(1 for _, t, _ in seen["cands"] if t == "saved")
        text = (f"Discover offered {plural(len(seen['cands']), 'website')} for run {run_id}, and {saved} "
                f"{'was' if saved == 1 else 'were'} saved. Each one shows what became of it.") if seen["cands"] else \
            f"Run {run_id} has no websites yet."
        return Out(text, run_id=run_id, extra={"shown": {"kind": "candidates", "rows": [], "more": len(seen["cands"]) > 30},
                                               "list": {"items": items}}, data={"candidates": len(seen["cands"])})
    chosen = rows
    label = "organisations"
    if what == "contacts":
        chosen, label = [r for r in rows if r["email"] or r["phone"]], "organisations with a public email or phone"
    elif what == "sent":
        chosen, label = [r for r in rows if r["handoff"] in ("sent", "pending_delivery")], "leads sent to the Outreach Agent"
    if not chosen:
        text = {"sent": f"Nothing from run {run_id} has been sent to the Outreach Agent.",
                "contacts": f"No organisation on run {run_id} has a public email or phone."}.get(what, f"Run {run_id} has no organisations yet.")
        return Out(text, run_id=run_id)
    shown = {"kind": "rows", "rows": [r["number"] for r in chosen], "more": False}
    return Out(f"Run {run_id} has {plural(len(chosen), label.split(' ', 1)[0] if what == 'all' else 'row')}: " + "; ".join(_named(r) for r in chosen[:10])
               if False else f"{len(chosen)} {label} on run {run_id}.",
               run_id=run_id, extra={"shown": shown, "list": {"items": _items_rows(chosen)}}, data={"rows": len(chosen)})


async def show_contacts(ctx: Ctx, args: dict[str, Any]) -> Out:
    """The contacts of the Verified rows as stored, with where each was read. Written by code from the database, with or
    without a model: no value is typed, completed or reformatted by anything else."""
    kit = _kit()
    if ctx.run_id is None:
        return await kit.db(_no_run)
    run_id = ctx.run_id

    def read(s: Session) -> dict[str, Any]:
        run = s.get(m.ResearchRun, run_id)
        return {"rows": contact_table.rows_of(s, run_id), "view": gate.view(s, run), "tally": gate.tally(s, run_id)}

    seen = await kit.db(read)
    rows, view = seen["rows"], seen["view"]
    if not rows:
        t = seen["tally"]
        why = "" if t["saved"] else " The run has saved no organisations yet."
        return Out(f"No organisation on run {run_id} has a Verified email or phone, so there are no contacts to show.{why}",
                   run_id=run_id, data={"contacts": 0})
    ready = view["ready"]
    n = len(rows)
    text = (f"{plural(n, 'Verified organisation')} with a public email or phone, each with the page it was read from. "
            "These are the stored values, unchanged. A public phone number is not proof that it is on WhatsApp: that is not "
            "checked here (UNVERIFIED), and nothing is sent to WhatsApp without consent.")
    buttons = ([S(workflow.approve_all(ready))] if ready else []) + [S(workflow.NOT_NOW)]
    return Out(text, run_id=run_id, buttons=buttons, stage="review", data={"contacts": n}, result={"contacts": n},
               extra={"contacts": {"run_id": run_id, "rows": contact_table.table(rows), "ready": ready,
                                   "csv": f"/runs/{run_id}/contacts.csv", "csv_label": "Download CSV with evidence"}})


async def show_ready(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    if ctx.run_id is None:
        return _nothing_waiting()

    def read(s: Session) -> dict[str, Any]:
        run = s.get(m.ResearchRun, ctx.run_id)
        return {"view": gate.view(s, run), "rows": gate.numbered(s, run.id), "note": run.flow_note}

    seen = await kit.db(read)
    rows, state = seen["rows"], seen["view"]["state"]
    ready = [r for r in rows if r["approvable"] and r["handoff"] not in ("sent", "pending_delivery")]
    if state != gate.AWAITING or not ready:
        text = NOTHING_WAITING
        if state == gate.NOTHING and seen["note"]:
            text = f"Nothing is waiting for approval. {seen['note']}"
        elif state == gate.SENT and seen["view"]["sent"]:
            text = f"Nothing is waiting for approval. {plural(seen['view']['sent'], 'lead')} from this search already went to the Outreach Agent."
        return Out(text, run_id=ctx.run_id)
    listing = "; ".join(_named(r) for r in ready[:12]) + ("; ..." if len(ready) > 12 else "")
    unv = len(rows) - len(ready)
    extra = f" {unv} more {'is' if unv == 1 else 'are'} Unverified or already decided and cannot be sent." if unv > 0 else ""
    return Out(f"{len(ready)} ready to send: {listing}.{extra} Say \"approve all verified\" to send them.", run_id=ctx.run_id,
               extra={"shown": {"kind": "rows", "rows": [r["number"] for r in ready], "more": False},
                      "list": {"items": _items_rows(ready)}}, data={"ready": len(ready)})


async def widen_area(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    mode = args.get("mode") or "ask"
    q = await kit.db(lambda s: dict(s.get(m.ResearchRun, state.run_id).query or {}))
    base = {k: q[k] for k in ("what", "city", "country", "limit", "exclude", "require", "local_terms") if q.get(k)}
    if mode == "ask":
        city = q.get("city") or "that place"
        order = dict(base)
        text = f"Which area of {city} should I search for {q.get('what') or 'organisations'}?"
        return Out(text, run_id=state.run_id, extra={"ask": {"kind": "order", "order": order, "missing": "area"}},
                   buttons=[S(workflow.NEW_SEARCH), S(workflow.NEVER_MIND)])
    busy = await kit.db(_busy)
    if busy:
        return _busy_out(busy, state)
    if mode == "city":
        if not q.get("area"):
            return Out(f"Run {state.run_id} already covers the whole city. Try another kind of organisation.", run_id=state.run_id)
        reply = kit.order_reply(base)
        return await _launch(ctx, reply["action"]["args"], reply["summary"].replace("Looking for", "Looking for", 1))
    if mode == "nearby":
        areas = list(args.get("areas") or [])
        if not areas:
            return Out("Which areas should I search? Tell me an area name.", run_id=state.run_id)
        order = {**base, "area": areas[0], "also_areas": areas[1:]}
        reply = kit.order_reply({**base, "area": areas[0]})
        if not reply.get("action"):
            return await _asking(ctx, order, reply["summary"])
        args2 = {**reply["action"]["args"], "also_areas": areas[1:]}
        text = f"Looking for {args2.get('limit')} {base.get('what')} near {', '.join(areas)}, {base.get('city')}."
        return await _launch(ctx, args2, text)
    order = {**base, "area": args.get("area")}
    reply = kit.order_reply(order, note=False) if _takes_note(kit) else kit.order_reply(order)
    if not reply.get("action"):
        return await _asking(ctx, order, reply["summary"])
    return await _launch(ctx, reply["action"]["args"], reply["summary"])


async def change_count(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    n = int(args.get("count") or 0)
    if state.status == "running":
        return _busy_out(await kit.db(_busy) or {"run_id": state.run_id}, state)
    most = _web().max_per_run
    if n > most:
        return Out(f"One run holds {most} organisations at most. Say {most} or fewer, or start a follow-up search for the rest.",
                   run_id=state.run_id)
    if n <= state.rows:
        return Out(f"Run {state.run_id} already has {plural(state.rows, 'organisation')}, so nothing was removed. "
                   "Say a higher number to look for more.", run_id=state.run_id)
    return await _pass(ctx, state.run_id, "more", {"limit": n},
                       f"Looking for more on run {state.run_id}: raising the count from {state.rows} to {n}.")


async def reverify(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    scope = args.get("scope") or "no_contact"

    def ids(s: Session) -> list[int]:
        run = s.get(m.ResearchRun, state.run_id)
        if scope == "known":
            return [i["company_id"] for i in known.for_run(s, run)]
        if scope == "all":  # Re-check with the model: every organisation of this run, read again with the model
            return [c.id for c, _ in gate.run_rows(s, run.id)]
        return [c.id for c, _ in gate.run_rows(s, run.id) if not any(review.contacts(s, c))]

    found = await kit.db(ids)
    if not found:
        return Out(f"Every organisation on run {state.run_id} already has a public email or phone." if scope != "known"
                   else f"Run {state.run_id} has no earlier organisations to re-verify.", run_id=state.run_id)
    where = ("from earlier runs" if scope == "known" else f"on run {state.run_id}" if scope == "all"
             else f"on run {state.run_id} without contact details")
    return await _pass(ctx, state.run_id, "fresh", {"company_ids": found},
                       f"Re-verifying {plural(len(found), 'organisation')} {where}. I will tell you what changed.")


async def approve_card(ctx: Ctx, args: dict[str, Any]) -> Out:
    return await _decide(ctx, Decision(intent="not_now" if args.get("answer") == "not_now" else "send_to_outreach"), "send_to_outreach")


async def _decide(ctx: Ctx, d: Decision, name: str) -> Out:
    from app.kit import decide_run

    token = current_chat_session.set(ctx.sid)
    try:
        done = await decide_run({**d.model_dump(), "by": ctx.by})
    finally:
        current_chat_session.reset(token)
    update = done["reply_update"]
    return Out(update["summary"], run_id=(update.get("payload") or {}).get("run_id"), payload=update.get("payload"),
               changed="decide_run" if done.get("changed") else None, result={"sent": done.get("sent", 0), "run_id": done.get("run_id")})


async def approve(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    rows = args.get("rows")
    if ctx.run_id is None:
        return _nothing_waiting()
    if rows == "which":
        state = await _state(ctx.run_id)
        return await _which(ctx, state, "approve")
    # The model may only ask for an approval the owner's own words contain.
    if ctx.by == "model" and not SAY_APPROVE.search(ctx.said):
        return await approve_card(ctx, {})
    if args.get("batch"):
        return await _decide(ctx, Decision(intent="approve_all", batch=int(args["batch"])), "approve")
    if args.get("confirm"):
        return await _decide(ctx, Decision(intent="confirm"), "approve")
    if args.get("only"):
        return await _decide(ctx, Decision(intent="approve_selected", only=args["only"]), "approve")
    if args.get("all") or rows == "all":
        return await _decide(ctx, Decision(intent="approve_all"), "approve")
    if rows:
        return await _decide(ctx, Decision(intent="approve_selected", rows=[int(n) for n in rows][:100]), "approve")
    return await _decide(ctx, Decision(intent="approve_all"), "approve")


async def _which(ctx: Ctx, state: workflow.State | None, action: str) -> Out:
    kit = _kit()
    shown = (ctx.last.get("shown") or {}).get("rows") or []
    names = {r["number"]: r["name"] for r in await kit.db(lambda s: gate.numbered(s, ctx.run_id))} if ctx.run_id else {}
    buttons = [S(f"{action.title()} row {n}") for n in shown[:3]] + [S(workflow.NOT_NOW)]
    return Out("Which one do you mean? " + ("; ".join(f"{n}. {names.get(n, '')}" for n in shown[:6]) + "." if shown else ""),
               run_id=ctx.run_id, extra={"ask": {"kind": "which", "action": action}, "shown": {"kind": "rows", "rows": shown, "more": False}},
               buttons=buttons[:4])


async def reject(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    if ctx.run_id is None:
        return _nothing_waiting()
    rows = args.get("rows")
    if args.get("all") or rows == "all":
        return await _decide(ctx, Decision(intent="reject", everything=True), "reject")
    if rows == "which":
        return await _which(ctx, None, "reject")
    if not rows:
        numbers = [r["number"] for r in await kit.db(lambda s: gate.numbered(s, ctx.run_id))]
        buttons = [S(f"Reject row {n}") for n in numbers[:3]] + [S(workflow.NOT_NOW)]
        return Out("Which rows should I reject? Tell me the row numbers, for example: reject 2.", run_id=ctx.run_id,
                   extra={"ask": {"kind": "rows", "action": "reject"}, "shown": {"kind": "rows", "rows": numbers, "more": False}},
                   buttons=buttons[:4])
    return await _decide(ctx, Decision(intent="reject", rows=[int(n) for n in rows][:100]), "reject")


async def send_to_outreach(ctx: Ctx, args: dict[str, Any]) -> Out:
    if ctx.run_id is None:
        return _nothing_waiting()
    return await approve_card(ctx, args)


async def cancel(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    if args.get("what") == "collecting":
        from app.services import web_pipeline

        if state.status != "running":
            return Out(f"Run {state.run_id} is not running. " + workflow.status_text(state), run_id=state.run_id)
        web_pipeline.STOP_REQUESTS.add(state.run_id)
        return Out(f"Stopping run {state.run_id}. What was found so far is kept and will be verified.", run_id=state.run_id,
                   changed="use_tool", result={"stopping": state.run_id})
    return await _decide(ctx, Decision(intent="cancel"), "cancel")


async def list_history(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()

    def read(s: Session) -> list[dict[str, Any]]:
        return [{"id": r.id, "label": workflow.place_words((r.query or {}).get("what"), (r.query or {}).get("area"), (r.query or {}).get("city")),
                 "state": r.flow_state or r.status} for r in workflow.last_runs(s, 5)]

    runs = await kit.db(read)
    if not runs:
        return Out(workflow.status_text(None), no_run=True, buttons=list(workflow.NO_RUN))
    items = [{"name": f"Run {r['id']}: {r['label']}", "tag": gate.LABELS.get(r["state"], r["state"]), "detail": f"open it with: Open run {r['id']}"} for r in runs]
    buttons = [S(f"Open run {r['id']}: {r['label']}") for r in runs[:3]] + [S(workflow.NEW_SEARCH)]
    return Out(f"Your last {plural(len(runs), 'search', 'searches')}, newest first.", run_id=ctx.run_id,
               extra={"shown": {"kind": "history", "rows": [], "more": False}, "list": {"items": items}}, buttons=buttons[:4])


async def explain(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    topic, stage = args.get("topic"), args.get("stage")
    if topic == "capabilities" or (not topic and not stage):
        return Out("I find organisations of any kind, anywhere in the world, and check each one on its own website for its "
                   "name, address, email and phone, showing the page every value came from. For \"top\" or \"best\" I look "
                   "for a published ranking and show it, and I answer research questions from pages I read now, with their "
                   "sources. You review what passed and approve it, and only then does it go to the Outreach Agent. What no "
                   "public source shows I leave empty, and I do not collect personal data about private people.",
                   run_id=ctx.run_id if False else None, buttons=None, no_run=ctx.run_id is None)
    if topic == "never_mind":
        return Out("Okay. I will not search for that. Tell me what to look for whenever you are ready.")
    if ctx.run_id is None:
        return await kit.db(_no_run)

    def read(s: Session) -> dict[str, Any]:
        run = s.get(m.ResearchRun, ctx.run_id)
        return {"funnel": progress.funnel(s, run), "state": workflow.state_of(s, run)}

    seen = await kit.db(read)
    f, state = seen["funnel"], seen["state"]
    if topic == "why_none":
        if state.ready:
            return Out(f"Run {state.run_id} has {state.ready} Verified {'organisation' if state.ready == 1 else 'organisations'} waiting for your approval. "
                       + funnel_text(f), run_id=state.run_id)
        return Out(funnel_text(f) + (" Nothing passed the checks, so nothing is ready." if not state.rows else ""), run_id=state.run_id,
                   data={"funnel": f})
    if topic == "funnel":
        return Out(funnel_text(f), run_id=state.run_id, data={"funnel": f})
    name = stage or "review"
    numbers = {"discover": f"On run {state.run_id}, Discover found {plural(f['discovered'], 'website')}.",
               "verify": f"On run {state.run_id}, {f['confirmed'] + f['dropped_verify']} websites were checked and {f['confirmed']} passed.",
               "review": f"On run {state.run_id}, {state.ready} {'is' if state.ready == 1 else 'are'} ready for your approval.",
               "outreach": f"On run {state.run_id}, {plural(state.sent, 'lead')} {'was' if state.sent == 1 else 'were'} sent so far."}[name]
    return Out(f"{STAGE_WORDS[name]} {numbers}", run_id=state.run_id, stage=name)


async def show_known(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    items = await kit.db(lambda s: known.for_run(s, s.get(m.ResearchRun, state.run_id)))
    if not items:
        return Out(f"Run {state.run_id} did not meet any organisation that was already saved.", run_id=state.run_id)
    listing = known.listing(items)
    buttons = [b for b in workflow.suggest(state) if b["label"] != workflow.SHOW_THEM]
    return Out(f"{plural(len(items), 'organisation')} from run {state.run_id} {'was' if len(items) == 1 else 'were'} already saved. "
               "Here they are with the contacts saved for them.", run_id=state.run_id, stage="discover", buttons=buttons[:4],
               extra={"shown": {"kind": "known", "rows": [], "ids": [i["company_id"] for i in items], "more": False}, "list": {"items": listing}})


def _sent_ids(s: Session, state: workflow.State) -> list[int]:
    run = s.get(m.ResearchRun, state.run_id)
    own = [r["id"] for r in gate.numbered(s, run.id) if r["handoff"] == "sent"]
    return list(dict.fromkeys(own + [i["company_id"] for i in known.for_run(s, run) if i["state"] == "sent"]))


async def resend_request(ctx: Ctx, args: dict[str, Any]) -> Out:
    kit = _kit()
    state = await _state(ctx.run_id)
    if state is None:
        return await kit.db(_no_run)
    ask = ctx.last.get("ask") or {}
    pending = ask if ask.get("kind") == "confirm" and ask.get("action") == "resend" else None
    if "confirm" in args and ctx.by == "code":
        if args["confirm"] is False:
            return Out("Okay. Nothing was sent again.", run_id=state.run_id)
        if not pending:
            return Out("Nothing was sent. There was no question waiting for your answer, so I did not send anything again.", run_id=state.run_id)
        done = await kit.resend(pending["company_ids"], "Sent again at the owner's request.", actor.current.get())
        n = len(done["sent"])
        text = f"Sent {plural(n, 'lead')} to the Outreach Agent again." + (f" {len(done['failed'])} could not be sent." if done["failed"] else "")
        text += " Each one carries a new reference and the reason, so Outreach can tell it is a repeat."
        return Out(text, run_id=state.run_id, changed="use_tool", result={"sent": n, "run_id": state.run_id})
    ids = await kit.db(lambda s: _sent_ids(s, state))
    if not ids:
        return Out("Nothing from this search has been sent to the Outreach Agent, so there is nothing to send again.", run_id=state.run_id)

    def when(s: Session) -> Any:
        log = kit.m.HandoffLog
        return s.scalar(select(log.created_at).where(log.lead_id.in_([review.lead_id(i) for i in ids]), log.to_target == "outreach",
                                                    log.status == "sent").order_by(log.created_at.desc()).limit(1))

    at = await kit.db(when)
    stamp = f" on {workflow.ist_stamp(at)}" if at else ""
    return Out(f"{plural(len(ids), 'lead')} already went to the Outreach Agent{stamp}. Send {'it' if len(ids) == 1 else 'them'} again? "
               "Outreach may then show a repeat. Nothing is sent unless you say yes.", run_id=state.run_id,
               extra={"ask": {"kind": "confirm", "action": "resend", "company_ids": ids, "token": uuid.uuid4().hex}},
               buttons=[S(workflow.YES_SEND_AGAIN), S(workflow.NO_DONT_SEND)])


async def answer_question(ctx: Ctx, args: dict[str, Any]) -> Out:
    """A plain research question, answered only from pages fetched now. Code checks every point against the page it
    cites; what no page supports is left out, and when nothing is found the reply says so."""
    from app.services import answers

    kit = _kit()
    question = " ".join(str(args.get("question") or ctx.said).split())[:400]
    if refusal := policy.check(question):
        return refused(ctx, refusal)
    runner = _runner()
    web = runner.settings.web
    if not (web.searxng_url and web.searxng_enabled and web.websites_enabled):
        return Out("I cannot answer that: web search is not set up, and I do not answer from memory.", ok=False,
                   run_id=ctx.run_id, no_run=ctx.run_id is None)
    redis = runner.redis
    search = runner.searcher(redis)
    try:
        provider = await kit.db(lambda s: kit.contact_provider(s, web.extraction_model))
        found = await answers.answer(question, search, runner.fetcher(redis), provider, web, redis=redis, prefix=runner.prefix)
    finally:
        await search.aclose()
    return Out(found["text"], ok=found["status"] == "answered", run_id=ctx.run_id, no_run=ctx.run_id is None,
               extra={"answer": {k: found[k] for k in ("question", "status", "points", "sources")}},
               buttons=[S(workflow.NEW_SEARCH), S(workflow.WHAT_CAN_YOU_DO)],
               result={"answer": found["status"], "sources": [x["url"] for x in found["sources"]][:8]})


TOOLS = {
    "start_research": start_research, "run_stage": run_stage, "show_run": show_run, "show_rows": show_rows,
    "show_ready": show_ready, "show_contacts": show_contacts, "widen_area": widen_area, "change_count": change_count, "reverify": reverify,
    "approve": approve, "reject": reject, "send_to_outreach": send_to_outreach, "cancel": cancel,
    "list_history": list_history, "explain": explain, "show_known": show_known, "resend_request": resend_request,
    "answer_question": answer_question,
}
# These only read: the model is shown their result and writes the answer. The others end the turn.
READ_ONLY = {"show_run", "show_rows", "show_ready", "list_history", "explain", "show_known"}


async def record(ctx: Ctx, name: str, args: dict[str, Any] | None, result: dict[str, Any]) -> None:
    """Every tool call goes in the audit log with its arguments and result, whoever asked for it. No key is ever in it."""
    kit = _kit()
    safe = {k: v for k, v in (args or {}).items() if k not in ("order",)}

    def write(s: Session) -> None:
        kit.audit(s, actor.current.get(), f"tool.{name}"[:64], args=safe, result=result, by=ctx.by, session=ctx.sid)

    await kit.db(write)


async def run(ctx: Ctx, name: str, args: dict[str, Any] | None) -> Out:
    """Checks the call, runs it, audits it. A refused call is returned as a result the model can read."""
    try:
        cleaned = clean(name, args, ctx) if ctx.by == "model" else dict(args or {})
        if name not in TOOLS:
            raise Refused(f"There is no tool called {name[:40]!r}.")
        out = await TOOLS[name](ctx, cleaned)
    except Refused as exc:
        out = Out(str(exc), ok=False, refused=True)
        cleaned = args or {}
    except Exception as exc:  # a tool that fails changes nothing the owner is not told about
        import logging

        logging.getLogger(__name__).exception("tool %s failed", name)
        out = Out(f"{name} could not be done: {type(exc).__name__}. Nothing was changed.", ok=False)
        cleaned = args or {}
    await record(ctx, name[:40], cleaned if isinstance(cleaned, dict) else {}, {"ok": out.ok, "text": out.text[:200], **out.result})
    return out
