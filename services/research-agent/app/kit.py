"""This service's chat, handoff, settings and key store (shared agent kit)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from sqlalchemy import select

from cargoflow_shared.agent_kit import Action, ActionError, AgentSpec, current_chat_session

from app import actor, geo, modelclient, policy
from app.brief import BRIEF_KEYS, SearchBrief, websites_in
from app.config import SERVICE_NAME, WebSettings
from app.db import Base
from app.handoff import ResearchKit
from app import models as rm
from app import workflow
from app.intent import NOTHING_WAITING, Decision
from app.services import gate, gate_text


class StartRun(BaseModel):
    what: str | None = Field(default=None, description="The kind of organisation to look for, in the owner's words.")
    city: str | None = Field(default=None, description="The place to search: a city, a district, a region or a country, as typed.")
    area: str | None = Field(default=None, description="A neighbourhood or landmark inside the place, or the X of 'near X'.")
    also_areas: list[str] = Field(default_factory=list, description="Neighbouring areas searched together with the area.")
    country: str | None = Field(default=None, description="Two-letter country code, when the owner named the country.")
    region: str | None = None
    world: bool = Field(default=False, description="True for a search of the whole world, with no place.")
    exclude: list[str] = Field(default_factory=list, description="Words that rule an organisation out.")
    websites: list[str] = Field(default_factory=list, description="Websites the owner gave, to check instead of searching.")
    limit: int | None = Field(default=None, description="How many to save. More than one run holds is cut to that.")
    asked: int | None = None
    at_least: int | None = None
    as_many: bool = False
    ranking: str | None = Field(default=None, description="top, best, largest or leading, when the owner asked for a ranking.")
    radius_km: float | None = None
    centre: list[float] | None = None
    local_terms: list[str] = Field(default_factory=list)
    language: str | None = None
    continues: int | None = None
    require: list[str] = Field(default_factory=list, description="Save only if website, email or phone is known.")
    corrected: list[dict[str, str]] = Field(default_factory=list, description="Words the owner mistyped, as {typed, used}.")


async def start_run(args: dict) -> dict:
    """Starts a search. The same code serves the chat and the page."""
    from app.main import runner
    from app.services.runner import AgentOff, InvalidPlace, NotConfigured, RunInProgress

    if not args.get("what"):
        raise ActionError("Say what kind of organisation to look for.")
    if refusal := policy.check(" ".join(str(args.get(k) or "") for k in ("what", "area", "city"))):
        raise ActionError(refusal.text)
    try:
        brief = SearchBrief(**{k: args[k] for k in BRIEF_KEYS if args.get(k)})
    except ValidationError as exc:
        raise ActionError("; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())) from None
    try:
        run = await runner.start("chat", city=args.get("city"), brief=brief)
    except (NotConfigured, InvalidPlace) as exc:
        raise ActionError(str(exc)) from None
    except AgentOff:
        raise ActionError("The Research Agent is switched off. Turn it on from the Agents page.") from None
    except RunInProgress:
        raise ActionError("A research run is already in progress.") from None
    return {"run_id": run.id, "mode": run.adapter_mode,
            "message": f"Research run #{run.id} started. Organisations appear on the page as each step finishes."}  # fmt: skip


async def decide_run(args: dict) -> dict:
    """What the owner said about approving, rejecting or sending. Code reads the run's real state and does the work;
    nothing is sent unless the run is waiting and the owner approved. Every reply says exactly what happened."""
    d = Decision.model_validate(args)
    session_id = current_chat_session.get()

    def look(s: Any) -> dict[str, Any] | None:
        run = gate.latest_run(s, session_id)
        if run is None:
            return None
        view = gate.view(s, run)
        asked = s.scalars(
            select(kit.m.ChatMessage).where(kit.m.ChatMessage.session_id == session_id, kit.m.ChatMessage.role == "assistant")
            .order_by(kit.m.ChatMessage.id.desc()).limit(1)
        ).first()
        prompted = bool(asked and ((asked.result or {}).get("payload") or {}).get("approval_prompt"))
        return {"run_id": run.id, "view": view, "rows": gate.numbered(s, run.id), "prompted": prompted,
                "note": run.flow_note}

    seen = await kit.db(look)

    async def reply(text: str, *, run: int | None = None, changed: bool = False, sent: int = 0, **payload: Any) -> dict[str, Any]:
        """The reply, its buttons and the stage they point to, from the run's state after the work was done."""
        rid = run if run is not None else (seen or {}).get("run_id")

        def state_of(s: Any) -> Any:
            row = s.get(rm.ResearchRun, rid) if rid else None
            return workflow.state_of(s, row) if row else None

        state = await kit.db(state_of)
        return {"message": text, "changed": changed, "sent": sent, "run_id": rid,
                "reply_update": {"summary": text, "payload": workflow.payload(state, **payload)}}

    if seen is None:
        return await reply("There is nothing to cancel." if d.intent == "cancel" else NOTHING_WAITING)
    run_id, view, rows = seen["run_id"], seen["view"], seen["rows"]
    state = view["state"]
    if d.intent == "cancel":
        try:
            done = await kit.cancel_run(run_id, actor.current.get())
        except gate.GateError as exc:
            return await reply(str(exc))
        if done["was_collecting"]:
            from app.services import web_pipeline

            web_pipeline.STOP_REQUESTS.add(run_id)
        return await reply("Cancelled the run. Nothing was sent.", changed=True)
    if d.intent == "not_now":
        await kit.not_now(run_id, actor.current.get())
        waiting = f" {view['ready']} lead{'s' if view['ready'] != 1 else ''} stay ready for you." if view["ready"] and state == gate.AWAITING else ""
        return await reply("Okay. Nothing was sent." + waiting)
    if d.batch is not None and d.intent in ("approve_all", "approve_selected"):
        try:
            done = await kit.approve_run(run_id, None, actor.current.get(), via="chat", batch=d.batch)
        except gate.GateError as exc:
            return await reply(str(exc))
        text = gate_text.sent_message(done, online=await kit.outreach_online() if done["sent"] else None)
        return await reply(f"Batch {d.batch}: {text}", changed=bool(done["sent"]), sent=len(done["sent"]))
    if state == gate.COLLECTING:
        complete = [b for b in view.get("batches") or [] if b["state"] == "complete" and b["ready"]]
        extra = (f" Batch {complete[0]['number']} is complete: say \"approve batch {complete[0]['number']}\" to send its "
                 f"{complete[0]['ready']} verified lead{'s' if complete[0]['ready'] != 1 else ''} now.") if complete else ""
        return await reply("The search is still running. Nothing is sent without your approval." + extra)
    ready = [r for r in rows if r["approvable"] and r["handoff"] not in ("sent", "pending_delivery")]
    if state != gate.AWAITING or not ready:
        if state == gate.NOTHING and seen["note"]:
            return await reply(f"Nothing is waiting for approval. {seen['note']}")
        if state == gate.CANCELLED:
            return await reply("That run was cancelled. " + NOTHING_WAITING)
        if state == gate.SENT and view["sent"]:
            n = view["sent"]
            return await reply(f"Nothing is waiting for approval. {n} lead{'s' if n != 1 else ''} from this search already went to the Outreach Agent.")
        return await reply(NOTHING_WAITING)
    named = lambda r: f"{r['number']}. {r['name']}" + (  # noqa: E731
        f" ({', '.join(x for x in (r['email'], r['phone']) if x)})" if r["email"] or r["phone"] else "")

    if d.intent == "show_ready":
        listing = "; ".join(named(r) for r in ready[:12]) + ("; ..." if len(ready) > 12 else "")
        unv = len(rows) - len(ready)
        extra = f" {unv} more {'is' if unv == 1 else 'are'} Unverified or already decided and cannot be sent." if unv > 0 else ""
        return await reply(f"{len(ready)} ready to send: {listing}.{extra} Say \"approve all verified\" to send them.")
    if d.intent == "send_to_outreach" or (d.intent == "confirm" and not seen["prompted"]):
        listing = "; ".join(named(r) for r in ready[:12]) + ("; ..." if len(ready) > 12 else "")
        if d.intent == "confirm":
            return await reply(f"{len(ready)} verified lead{'s are' if len(ready) != 1 else ' is'} ready, but you have not asked me to send them. "
                         "Say \"approve all verified\" to send them to the Outreach Agent.")
        return await reply(
            f"Ready to send {len(ready)} verified lead{'s' if len(ready) != 1 else ''} to the Outreach Agent: {listing}. "
            "Nothing has been sent. Click Approve and send, or say \"yes\" to send them all, or \"not now\".",
            approval_prompt=True, ready=len(ready),
        )
    if d.intent == "reject":
        wanted = [r for r in rows if r["number"] in d.rows] if not d.everything else ready
        missing = [n for n in d.rows if n not in {r["number"] for r in rows} and n != -1]
        if -1 in d.rows and rows:
            wanted = [*wanted, rows[-1]]
        if missing:
            return await reply(f"There is no row {missing[0]}. The table has {len(rows)} rows. Nothing was changed.")
        try:
            done = await kit.reject_rows(run_id, [r["id"] for r in wanted], actor.current.get())
        except gate.GateError as exc:
            return await reply(str(exc))
        return await reply(gate_text.rejected_message(done), changed=bool(done["rejected"]))
    # approve_all, a "yes" after the question, or approve_selected
    ids: list[int] | None = None
    if d.intent == "approve_selected":
        numbers = {r["number"]: r for r in rows}
        if d.only:
            chosen = [r for r in ready if r[d.only]]
            if not chosen:
                return await reply(f"None of the ready leads has a public {d.only}, so nothing was sent.")
        else:
            wanted_numbers = [rows[-1]["number"] if n == -1 else n for n in d.rows]
            missing = [n for n in wanted_numbers if n not in numbers]
            if missing:
                return await reply(f"There is no row {missing[0]}. The table has {len(rows)} rows. Nothing was sent.")
            chosen = [numbers[n] for n in dict.fromkeys(wanted_numbers)]
        ids = [r["id"] for r in chosen]
    try:
        done = await kit.approve_run(run_id, ids, actor.current.get(), via="chat")
    except gate.GateError as exc:
        return await reply(str(exc))
    text = gate_text.sent_message(done, online=await kit.outreach_online() if done["sent"] else None)
    return await reply(text, changed=bool(done["sent"]), sent=len(done["sent"]))


def order_reply(order: dict[str, Any], note: bool = True) -> dict[str, Any]:
    """Ask for what is missing, or start the run. Used by the fixed rules and by the model alike. No place and no
    kind of organisation is ever refused here: the only questions are "what?" and "where?"."""
    web = WebSettings.from_env()
    what, area, city, world = order.get("what"), order.get("area"), order.get("city"), bool(order.get("world"))
    sites = bool(order.get("websites"))
    if not what:
        where = (f" near {area}" + (f", {city}" if city else "")) if area else (f" in {city}" if city else (" worldwide" if world else ""))
        return {"summary": f"What kind of organisation should I look for{where}?"}
    if not (city or area or world or sites):
        return {"summary": f"Where should I search for {what}? Name a city, a region or a country, or say worldwide."}
    if area and not city and not order.get("centre") and not sites:
        return {"summary": f"Which city is {area} in?"}
    order = dict(order)
    asked = order.get("limit")
    if order.get("as_many") and not asked:
        order["limit"] = asked = web.max_per_run
    # No number given: the default is used and the chat says so, once. A count is never asked for.
    defaulted = not asked and not sites
    if defaulted:
        order["limit"] = web.default_count
    over = bool(asked and asked > web.max_per_run)
    if over:
        order["asked"], order["limit"] = asked, web.max_per_run
    count = order.get("limit")
    # The place as far as it is known: "<city>, <state>, <country>" once it was looked up, as typed before that.
    country = geo.country_name(order.get("country")) if order.get("country") else None
    named = ", ".join(dict.fromkeys(p for p in (city, order.get("region"), country) if p))
    where = (" worldwide" if world else f" near {area}, {named}" if area and named else f" near {area}" if area
             else f" in {named}" if named else " on the websites you gave")
    rank = f"the {order['ranking']} " if order.get("ranking") else ""
    what = workflow.kind_label(what, count)  # "find 10 hospitals", never "find 10 hospital"
    # The first line always says what was understood, so a misreading is caught at once.
    if order.get("as_many") and not over:
        text = f"I understand: find as many {what}{where} as one run holds ({count}). Say a number to change it."
    else:
        text = f"I understand: find {rank}{count or ''} {what}{where}. Say a number to change it.".replace("  ", " ")
    if over:
        text += (f" You asked for {asked}. One run holds at most {web.max_per_run}, so this run looks for {web.max_per_run}; "
                 "the rest can come in a follow-up run.")
    for fix in order.get("corrected") or []:
        text += f" I read “{fix['typed']}” as “{fix['used']}”."
    if order.get("ranking"):
        text += " I will look for a published ranking first and show its source; if there is none I will say so."
    if defaulted and note:
        text += f" You gave no number, so I used the default of {web.default_count}."
    if count and web.batches(count) > 1:
        text += f" It is collected in batches of {web.batch_size}, and each batch can be approved on its own."
    return {"summary": text, "action": {"name": "start_run", "args": order}}


spec = AgentSpec(
    agent_id="research",
    service=SERVICE_NAME,
    name="Research Agent",
    # The owner orders searches here: "cost accountants" or "managers" is not a request for a salesperson.
    detect_triggers=False,
    prompt_dir=Path(__file__).resolve().parents[1] / "prompts",
    actions=[
        Action(
            name="start_run",
            description="Start a research run that finds organisations of any kind, anywhere, and adds them to the page.",
            handler=start_run,
            params=StartRun,
            refreshes=["research"],
        ),
        Action(
            name="decide_run",
            description="Approve, reject, show or cancel the leads of the run that is waiting. Only a person's approval sends.",
            handler=decide_run,
            params=Decision,
            refreshes=["research"],
        ),
    ],
    tools=["web_company_search"],
)
kit = ResearchKit(spec, Base, order_reply=order_reply, websites=websites_in, provider_factory=modelclient.build_provider)
