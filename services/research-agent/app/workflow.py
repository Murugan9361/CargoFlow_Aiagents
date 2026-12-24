"""Where a run is in the workflow, said in plain words, and the buttons that follow from it. All of it is code:
every number is counted from the database, and the model may only reword a button, never choose one.

The workflow is: User query -> Discover -> Verify -> Review -> (the owner approves) -> Outreach.
"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app import request
from app.clock import IST, ist_stamp  # noqa: F401  (re-exported: the chat and the tests format times here)
from app import geo
from app.services import gate, known, review

# The fixed texts of the buttons. A click sends exactly this text, and app/understand.py reads it again.
WHAT_CAN_YOU_DO = "What can you do?"
RECENT_SEARCHES = "Show my recent searches"
WORLDWIDE = "Worldwide"
ORGANISATION_INSTEAD = "Search for an organisation instead"
STOP_AND_USE = "Stop and use what's found"
SHOW_SO_FAR = "Show what's found so far"
RUN_VERIFY = "Run Verify"
SHOW_CANDIDATES = "Show the candidates"
WIDER_AREA = "Search a wider area"
OTHER_KIND = "Search another kind of organisation"
GO_TO_REVIEW = "Go to Review"
SHOW_CONTACTS = "Show contacts found"
REVERIFY_NO_CONTACT = "Re-verify the ones without contact"
REJECT_SOME = "Reject some"
NOT_NOW = "Not now"
REVIEW_AND_UNTICK = "Review and untick"
SHOW_SENT = "Show what was sent"
OTHER_AREA = "Search another area"
NEW_SEARCH = "Start a new search"
TRY_AGAIN = "Try again"
SHOW_THEM = "Show them"
REVERIFY_THEM = "Re-verify them for fresh contact details"
SEND_AGAIN = "Send again to Outreach"
SPECIFIC_AREA = "Search a specific area"
WHOLE_CITY = "Search the whole city"
YES_SEND_AGAIN = "Yes, send again"
NO_DONT_SEND = "No, don't send"
NEVER_MIND = "Never mind"
RECHECK_WITH_MODEL = "Re-check with the model"  # after a run in basic mode, once the model is back


def approve_all(n: int) -> str:
    return f"Approve all {n}"


def show_ready(n: int) -> str:
    return f"Show the {n} ready"


def nearby_label(area: str | None, neighbours: list[str]) -> str:
    return f"Search nearby areas ({', '.join([area, *neighbours])})" if area and neighbours else (WHOLE_CITY if area else SPECIFIC_AREA)


@dataclass
class State:
    """Everything the buttons depend on. `focus` is the step a reply is about ("verify" right after a Verify pass)."""

    run_id: int | None = None
    status: str = ""  # running, completed, failed, budget_stopped
    flow: str = ""  # the approval gate's state
    ready: int = 0  # Verified rows nobody has sent yet
    rows: int = 0  # rows in the Review table
    sent: int = 0
    candidates: int = 0  # every website the search offered
    retryable: int = 0  # websites Verify could try again
    without_contact: int = 0  # saved rows with no public email or phone
    known: int = 0  # organisations this search met that were already saved
    known_sent: int = 0
    focus: str = ""
    what: str | None = None
    area: str | None = None
    city: str | None = None
    count: int = 0
    nearby: list[str] = field(default_factory=list)
    note: str | None = None
    world: bool = False
    ranking: str | None = None
    batches_ready: list[int] = field(default_factory=list)  # complete batches of a running search with leads to approve
    recheck: bool = False  # the run was made in basic mode and the model can be used again
    with_email: int = 0  # of the ready rows: those with a public email
    phone_only: int = 0  # of the ready rows: those with a phone and no email


def S(label: str, send: str | None = None) -> dict[str, str]:
    return {"label": label, "send": send or label}


NO_RUN = [S(WHAT_CAN_YOU_DO), S(RECENT_SEARCHES)]
REFUSED = [S(ORGANISATION_INSTEAD), S(WHAT_CAN_YOU_DO)]


def approve_batch(n: int) -> str:
    return f"Approve batch {n}"


def suggest(state: State | None, focus: str | None = None) -> list[dict[str, str]]:
    """2 to 4 buttons for the state the workflow is in. The same state always gives the same buttons."""
    if state is None or not state.run_id:
        return list(NO_RUN)
    focus = state.focus if focus is None else focus
    flow = state.flow
    if state.status == "running" or flow == gate.COLLECTING:
        ready = [S(approve_batch(n)) for n in state.batches_ready[:1]]
        return [S(STOP_AND_USE), S(SHOW_SO_FAR), *ready]
    if state.status == "failed" or flow == gate.FAILED:
        return [S(TRY_AGAIN), S(SHOW_CANDIDATES), S(NEW_SEARCH)]
    if flow == gate.CANCELLED:
        return [S(NEW_SEARCH), S(SHOW_CANDIDATES), S(WHAT_CAN_YOU_DO)]
    if state.known and not state.rows:  # every match was already saved: say what can be done instead of stopping
        out = [S(SHOW_THEM), S(nearby_label(state.area, state.nearby)), S(OTHER_KIND), S(REVERIFY_THEM)]
        return [*out, S(SEND_AGAIN)] if state.known_sent else out
    if flow == gate.AWAITING and state.ready:
        if focus == "verify":
            return [S(GO_TO_REVIEW), S(SHOW_CONTACTS),
                    S(REVERIFY_NO_CONTACT) if state.without_contact else S(show_ready(state.ready))]
        return [S(approve_all(state.ready)), S(REVIEW_AND_UNTICK), S(RECHECK_WITH_MODEL) if state.recheck else S(NOT_NOW)]
    if flow in (gate.SENT, gate.APPROVED, gate.SENDING) or state.sent:
        return [S(SHOW_SENT), S(OTHER_AREA), S(NEW_SEARCH)]
    if state.retryable:
        return [S(RUN_VERIFY), S(SHOW_CANDIDATES), S(WIDER_AREA)]
    return [S(WIDER_AREA), S(OTHER_KIND), S(SHOW_CANDIDATES)]


def stage_of(state: State | None, focus: str | None = None) -> str | None:
    """The stage the buttons point to, which the left panel highlights."""
    if state is None or not state.run_id:
        return None
    focus = state.focus if focus is None else focus
    if state.status == "running" or state.flow == gate.COLLECTING:
        return "discover"
    if state.flow in (gate.SENT, gate.APPROVED, gate.SENDING):
        return "outreach"
    if state.known and not state.rows:
        return "discover"
    if state.flow == gate.AWAITING and state.ready:
        return "verify" if focus == "verify" else "review"
    if state.retryable:
        return "verify"
    return "discover"


def payload(state: State | None, *, stage: str | None = None, focus: str | None = None, **extra: Any) -> dict[str, Any]:
    """What every reply carries besides its words: the buttons, the stage they point to and the run the reply is about."""
    out: dict[str, Any] = {
        "suggestions": suggest(state, focus),
        "stage": stage or stage_of(state, focus),
        "run_id": state.run_id if state else None,
    }
    return out | {k: v for k, v in extra.items() if v is not None}


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def place_words(what: str | None, area: str | None, city: str | None, world: bool = False) -> str:
    """The request in a few words: the kind of organisation and where."""
    where = "worldwide" if world else (f"near {area}, {city}" if area and city else (f"near {area}" if area else (f"in {city}" if city else "")))
    return f"{what or 'organisations'} {where}".strip()


def kind_label(what: str | None, count: int | None = None) -> str:
    """The kind of organisation as it is said to the owner: plural unless exactly one was asked for."""
    words = (what or "").split()
    if not words or count == 1:
        return " ".join(words)
    words[-1] = request.plural(words[-1])
    return " ".join(words)


def title_of(q: dict[str, Any] | None) -> str:
    """A run's own title, from its own request: never from another run."""
    q = q or {}
    if not q.get("what"):
        return "Search"
    # "Hospitals in <place>": the count is its own card ("Requested 10"), not part of the title. A ranking keeps its
    # number, because "Top 10 hospitals" is what was asked for.
    head = f"{q['ranking'].capitalize()} {q.get('limit') or ''}".strip() if q.get("ranking") else ""
    kind = q["what"] if head else kind_label(q["what"], q.get("limit"))
    text = f"{head} {place_words(kind, q.get('area'), q.get('city'), bool(q.get('world')))}".strip()
    return text[:1].upper() + text[1:]


def draft(order: dict[str, Any], status: str, reason: str | None = None) -> dict[str, Any]:
    """A request that has no run yet (a question is open, or it could not start): what the left panel shows for it."""
    return {
        "title": title_of(order), "what": order.get("what"), "place": order.get("city"), "area": order.get("area"),
        "country": order.get("country"), "country_name": geo.country_name(order.get("country")), "world": bool(order.get("world")),
        "count": order.get("limit"), "ranking": order.get("ranking"), "status": status, "reason": reason,
    }


def state_of(s: Session, run: m.ResearchRun, focus: str = "") -> State:
    """The state of one run, counted from the database. May settle the gate, so the caller commits."""
    from app.services import web_pipeline  # here: the pipeline's neighbours import this package

    view = gate.view(s, run)
    q = run.query or {}
    candidates = s.scalar(select(func.count()).select_from(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run.id)) or 0
    items = known.for_run(s, run)
    saved = gate.run_rows(s, run.id)
    area, city = q.get("area"), q.get("city")
    waiting = [b["number"] for b in view.get("batches") or [] if b["state"] == "complete" and b["ready"]] \
        if view["state"] == gate.COLLECTING else []
    from app import modelstate  # here: the model state reads the config, which the page also reads

    basic = ((run.report or {}).get("model") or {}).get("state") == "unavailable"
    waiting_rows = gate.ready(s, run.id)
    return State(
        with_email=sum(1 for r in waiting_rows if r["email"]), phone_only=sum(1 for r in waiting_rows if not r["email"] and r["phone"]),
        recheck=basic and modelstate.unavailable() is None,
        run_id=run.id, status=run.status, flow=view["state"], ready=view["ready"], rows=len(saved), sent=view["sent"],
        candidates=candidates, retryable=len(web_pipeline.retry_rows(s, run.id, "verify")),
        without_contact=sum(1 for company, _ in saved if not any(review.contacts(s, company))),
        known=len(items), known_sent=sum(1 for i in items if i["state"] == "sent"), focus=focus,
        what=q.get("what"), area=area, city=city, count=int(q.get("limit") or 0),
        nearby=[], note=run.flow_note, world=bool(q.get("world")), ranking=q.get("ranking"), batches_ready=waiting,
    )


def history_label(run: m.ResearchRun) -> str:
    """The button for opening an earlier run: "Open run 3: <kind> near <area>, <place>"."""
    q = run.query or {}
    return f"Open run {run.id}: {place_words(q.get('what'), q.get('area'), q.get('city'), bool(q.get('world')))}"


def last_runs(s: Session, n: int = 3) -> list[m.ResearchRun]:
    return list(s.scalars(select(m.ResearchRun).where(m.ResearchRun.adapter_mode == "web").order_by(m.ResearchRun.id.desc()).limit(n)))


def status_text(state: State | None) -> str:
    """One true paragraph about where the run is and what comes next."""
    if state is None or not state.run_id:
        return ("There is no active run. Tell me what to look for and where: any kind of organisation, any place in the "
                "world. You can also ask me a research question.")
    r = f"Run {state.run_id}"
    if state.status == "running" or state.flow == gate.COLLECTING:
        return f"{r} is still running. When it finishes I will tell you what it found. Nothing is sent without your approval."
    if state.status == "failed" or state.flow == gate.FAILED:
        return f"{r} did not finish{': ' + state.note.rstrip('.') if state.note else ''}. I can try it again or start a new search."
    if state.flow == gate.CANCELLED:
        return f"{r} was cancelled and nothing was sent. You can start a new search."
    if state.flow == gate.AWAITING and state.ready:
        return (f"{r}: {ready_line(state)} They are waiting for your approval. Approve all, review and untick some, or say not now. "
                "Nothing has been sent.")
    if state.flow in (gate.SENT, gate.APPROVED, gate.SENDING) or state.sent:
        return (f"{r}: {plural(state.sent, 'lead')} {'was' if state.sent == 1 else 'were'} sent to the Outreach Agent. Nothing else is pending. "
                "You can search another area or start a new search.")
    if state.known and not state.rows:
        return f"{r} found nothing new: {known_sentence(state)} I can show them, search nearby areas or another kind of organisation."
    if state.retryable:
        return (f"{r} has nothing to send yet: {plural(state.retryable, 'website')} could not be checked. "
                "Run Verify tries them again.")
    return f"{r} has nothing to send. Try a wider area or another kind of organisation."


def ready_line(state: State) -> str:
    """"29 hospitals are ready: 24 with email, 5 phone only." Written from the counts of the rows that can be approved."""
    n = state.ready
    kind = kind_label(state.what, n) or ("organisation" if n == 1 else "organisations")
    return f"{n} {kind} {'is' if n == 1 else 'are'} ready: {state.with_email} with email, {state.phone_only} phone only."


def known_sentence(state: State) -> str:
    n = state.known
    if state.known_sent >= n:
        return f"all {n} matching organisations were already saved and are with the Outreach Agent." if n != 1 else \
            "the one matching organisation was already saved and is with the Outreach Agent."
    return f"{plural(n, 'matching organisation')} {'was' if n == 1 else 'were'} already saved by earlier runs."
