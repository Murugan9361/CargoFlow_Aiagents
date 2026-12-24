"""Reads what the owner typed with fixed rules: no model, no network, so a rate limit never stops a command.

A message that is a button, a short command ("run the verify modul"), a typed search order, an approval, a simple
question or the answer to the question just asked is turned into one tool call here. Anything else goes to the model.
Every tool is run by code (app/tools.py): reading a message never changes anything.
"""

import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import Any

from app import intent, workflow
from app.brief import complete, from_message, place_of, usual_category


@dataclass(frozen=True)
class Call:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


# ---- stage commands, with typos ---------------------------------------------------------------------------------

_STAGE_WORDS = {
    "verify": "verify", "verifying": "verify", "verification": "verify", "verifications": "verify", "verified": "verify",
    "discover": "discover", "discovery": "discover", "discovering": "discover",
    "review": "review", "reviewing": "review",
}
_FILLER = frozenset(
    "run the a an module modul moduel mod stage step phase part start begin go goto to now please pls plz again them it this "
    "that do re rerun redo open show and then once more one just can you could would for me on of these those all everything "
    "also too retry try".split()
)
_NEXT = frozenset("next continue proceed onward forward whats what's".split())
_CHECK = re.compile(
    r"^(?:please\s+|pls\s+)?(?:check|verify|validate|confirm|re-?check)\s+(?:the\s+|their\s+|all\s+|these\s+)?"
    r"(?:emails?|e-mails?|contacts?|contact details|phones?|phone numbers?|numbers?|websites?)(?:\s+again)?[\s.!]*$", re.I)
_QUESTION_START = re.compile(r"^(what|why|how|where|who|which|when|is|are|does|did|will)\b", re.I)


def _stage_word(word: str) -> str | None:
    if word in _STAGE_WORDS:
        return _STAGE_WORDS[word]
    if len(word) < 5:
        return None
    close = get_close_matches(word, list(_STAGE_WORDS), n=1, cutoff=0.75)
    return _STAGE_WORDS[close[0]] if close else None


def stage_command(text: str) -> str | None:
    """"verify" | "discover" | "review" | "next" when the whole message is a command for that stage, else None."""
    if _CHECK.match(text.strip()):
        return "verify"
    words = re.findall(r"[a-z']+", text.lower())
    if not words or len(words) > 9 or "?" in text and _QUESTION_START.match(text.strip()):
        return None
    if _QUESTION_START.match(text.strip()) and not set(words) <= (_FILLER | _NEXT | set(_STAGE_WORDS)):
        return None
    stages = [(i, s) for i, w in enumerate(words) if (s := _stage_word(w))]
    others = [w for i, w in enumerate(words) if w not in _FILLER and not any(i == j for j, _ in stages)]
    if stages:
        return stages[0][1] if not [w for w in others if w not in _NEXT] else None
    if all(w in _FILLER or w in _NEXT for w in words) and any(w in _NEXT for w in words):
        return "next"
    return None


# ---- the same search somewhere else -----------------------------------------------------------------------------

_PLACE = r"(?P<place>[A-Za-z][A-Za-z0-9 .,'-]{1,40}?)"
_SAME = [
    re.compile(rf"^(?:and\s+)?(?:now\s+)?(?:please\s+)?(?:do|try|run|search|look)\s+(?:the\s+)?(?:same|that|it)(?:\s+thing)?\s+"
               rf"(?:for|in|near|at|around)\s+{_PLACE}[\s.?!]*$", re.I),
    re.compile(rf"^(?:and\s+)?same\s+(?:thing\s+)?(?:for|in|near|at|around)\s+{_PLACE}[\s.?!]*$", re.I),
    re.compile(rf"^(?:and\s+)?(?:now\s+)?(?:try|what\s+about|how\s+about|and\s+in|and\s+near|in|near)\s+(?:in\s+|near\s+)?{_PLACE}[\s.?!]*$", re.I),
]


def same_elsewhere(text: str) -> str | None:
    for pattern in _SAME:
        if m := pattern.match(text.strip()):
            place = m["place"].strip(" .,")
            if place and len(place.split()) <= 4 and place.casefold() not in {"it", "them", "that", "this", "verify", "review"}:
                return place.title() if place.islower() else place
    return None


# ---- rows named in words -----------------------------------------------------------------------------------------

_ORDINAL_WORDS = re.compile(r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|1st|2nd|3rd|4th|5th|last|"
                            r"that one|this one|the other one)\b", re.I)


def references(text: str, shown: list[int] | None) -> list[int] | str:
    """Row numbers a message names. With a list on screen, "second" and "that one" mean its second or only row; with
    none, they mean the Review table's own numbering. "which" if "that one" could be any of several rows."""
    t = text.lower()
    found = _ORDINAL_WORDS.findall(t)
    numbers = intent.rows_in(re.sub(r"\b(that|this|the other) one\b", " ", t))
    if shown and found:
        out: list[int] = []
        for n in numbers:
            position = len(shown) if n == -1 else n
            if 0 < position <= len(shown):
                out.append(shown[position - 1])
        if re.search(r"\b(that|this) one\b", t) and not out:
            return [shown[0]] if len(shown) == 1 else "which"
        return out or numbers
    if re.search(r"\b(that|this) one\b", t) and not numbers:
        return "which"
    return numbers


# ---- the buttons -----------------------------------------------------------------------------------------------

W = workflow
_BUTTONS: dict[str, Call] = {
    W.WHAT_CAN_YOU_DO: Call("explain", {"topic": "capabilities"}),
    W.STOP_AND_USE: Call("cancel", {"what": "collecting"}),
    W.SHOW_SO_FAR: Call("show_run", {}),
    W.RUN_VERIFY: Call("run_stage", {"stage": "verify"}),
    W.RECHECK_WITH_MODEL: Call("reverify", {"scope": "all"}),
    W.SHOW_CANDIDATES: Call("show_rows", {"what": "candidates"}),
    W.WIDER_AREA: Call("widen_area", {"mode": "city"}),
    W.WHOLE_CITY: Call("widen_area", {"mode": "city"}),
    W.OTHER_KIND: Call("start_research", {"keep_place": True}),
    W.GO_TO_REVIEW: Call("run_stage", {"stage": "review"}),
    W.SHOW_CONTACTS: Call("show_rows", {"what": "contacts"}),
    W.REVERIFY_NO_CONTACT: Call("reverify", {"scope": "no_contact"}),
    W.REJECT_SOME: Call("reject", {"rows": []}),
    W.REVIEW_AND_UNTICK: Call("show_ready", {}),
    W.NOT_NOW: Call("send_to_outreach", {"answer": "not_now"}),
    W.SHOW_SENT: Call("show_rows", {"what": "sent"}),
    W.OTHER_AREA: Call("widen_area", {"mode": "ask"}),
    W.SPECIFIC_AREA: Call("widen_area", {"mode": "ask"}),
    W.NEW_SEARCH: Call("start_research", {}),
    W.TRY_AGAIN: Call("start_research", {"again": True}),
    W.SHOW_THEM: Call("show_known", {}),
    W.REVERIFY_THEM: Call("reverify", {"scope": "known"}),
    W.SEND_AGAIN: Call("resend_request", {}),
    W.YES_SEND_AGAIN: Call("resend_request", {"confirm": True}),
    W.NO_DONT_SEND: Call("resend_request", {"confirm": False}),
    W.NEVER_MIND: Call("explain", {"topic": "never_mind"}),
    W.RECENT_SEARCHES: Call("list_history", {}),
    W.ORGANISATION_INSTEAD: Call("start_research", {}),
}
_BUTTONS_FOLDED = {k.casefold(): v for k, v in _BUTTONS.items()}


def is_button(text: str) -> bool:
    t = text.strip()
    return (t.casefold() in _BUTTONS_FOLDED or bool(re.fullmatch(r"Approve all \d+(?: verified)?|Show the \d+ ready", t))
            or bool(re.match(r"Search nearby areas \(|Open run \d+:", t)) or bool(re.fullmatch(r"Approve batch \d+", t)))


def _button(text: str) -> Call | None:
    t = text.strip()
    if call := _BUTTONS_FOLDED.get(t.casefold()):
        return call
    if re.fullmatch(r"Approve all \d+(?: verified)?", t):
        return Call("approve", {"rows": "all"})
    if re.fullmatch(r"Show the \d+ ready", t):
        return Call("show_ready", {})
    if m := re.fullmatch(r"Approve batch (\d+)", t):
        return Call("approve", {"batch": int(m.group(1))})
    if m := re.fullmatch(r"Search nearby areas \((.+)\)", t):
        names = [n.strip() for n in m.group(1).split(",") if n.strip()]
        return Call("widen_area", {"mode": "nearby", "areas": names})
    if m := re.match(r"Open run (\d+):", t):
        return Call("show_run", {"run_id": int(m.group(1)), "open": True})
    return None


# ---- simple questions ---------------------------------------------------------------------------------------------

_STAGE_NAME = r"(discover(?:y)?|verify|verification|review|outreach)"
# "i need the original email or whatsapp numbers", "give me the phone numbers": the contact table of the current run.
_KIND = r"(?:e-?mail(?:s| addresses| ids?)?|whatsapp(?: numbers?)?|phone(?: numbers?)?|numbers?|contacts?(?: details| info)?)"
_WANT_CONTACTS = re.compile(
    r"^(?:i\s+(?:need|want|would like)|give me|send me|show me|get me|can i (?:get|have)|let me see|i['’]?d like)\s+"
    r"(?:(?:all|the|these|those|their|its|my)\s+)*(?:(?:original|real|actual|public|verified|found|saved|exact)\s+)*"
    rf"{_KIND}(?:\s*(?:,|or|and|&)\s*{_KIND})*"
    r"(?:\s+(?:of|for|from)\s+(?:them|these|those|this run|the run|the organisations))?[\s?!.]*$", re.I)
_QUESTIONS: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(r"^(?:what can you do|what do you do|what are you|help|help me|how do(?:es)? (?:this|it|you) work)\b", re.I),
     Call("explain", {"topic": "capabilities"})),
    (re.compile(r"^(?:what(?:'s| is| happens| now)?\s*(?:next|now)|what should i do(?: next)?|where are we|status|what now)\b[\s?!.]*$", re.I),
     Call("show_run", {"status": True})),
    (re.compile(r"^why\b.*\b(?:0|zero|no|none|nothing|not|only)\b.*\b(?:verified|results?|found|ready|approved|saved|passed)\b", re.I),
     Call("explain", {"topic": "why_none"})),
    (re.compile(r"^where did\b.*\b(?:go|went)\b|^what happened to (?:the|them|those)\b", re.I), Call("explain", {"topic": "funnel"})),
    (re.compile(rf"^what(?:'s| is| does| are)?\s+(?:the\s+)?{_STAGE_NAME}\b", re.I), None),  # filled in read()
    (re.compile(r"^(?:show |list )?(?:my )?(?:search )?(?:history|recent searches|past searches|previous searches)[\s?!.]*$", re.I),
     Call("list_history", {})),
    (re.compile(r"^(?:show|list)(?: me)?(?: all)?(?: the)? candidates[\s?!.]*$", re.I), Call("show_rows", {"what": "candidates"})),
    (re.compile(r"^(?:show|list)(?: me)?(?: the)? (?:contacts?|contacts? found)[\s?!.]*$", re.I), Call("show_rows", {"what": "contacts"})),
    (_WANT_CONTACTS, Call("show_contacts", {})),
    (re.compile(r"^(?:show|list|what)(?: me)?(?: the)?(?: was| were)? (?:sent|what was sent)[\s?!.]*$", re.I), Call("show_rows", {"what": "sent"})),
    (re.compile(r"^(?:change|set|make|raise|increase|update)\s+(?:the\s+)?(?:count|number|limit|it)\s+(?:to\s+)?(\d{1,4})[\s.!]*$", re.I), "count"),
]


def _question(text: str) -> Call | None:
    t = text.strip()
    for pattern, call in _QUESTIONS:
        m = pattern.match(t)
        if not m:
            continue
        if call == "count":
            return Call("change_count", {"count": int(m.group(1))})
        if call is None:
            name = m.group(1).lower()
            stage = {"discovery": "discover", "verification": "verify"}.get(name, name)
            return Call("explain", {"stage": stage})
        return call
    return None


# ---- the answer to the question just asked ----------------------------------------------------------------------

def _answer(text: str, last: dict[str, Any]) -> Call | None:
    ask = last.get("ask") or {}
    t = text.strip()
    if not ask or not t:
        return None
    if ask.get("kind") == "confirm":
        return None  # only the exact button texts confirm a resend: read() handles them
    words = t.split()
    if ask.get("kind") == "place" and "?" not in t and len(words) <= 8:
        # The one question about a place with several meanings: a button's exact text, or the place typed again.
        for option in ask.get("options") or []:
            if option.get("label", "").casefold() == t.casefold():
                return Call("start_research", {"order": option["order"], "answer": True, "settled": True})
        order = {k: v for k, v in dict(ask.get("order") or {}).items() if k not in ("city", "area", "country", "region", "centre")}
        return Call("start_research", {"order": order | place_of(t), "answer": True, "asked_place": True})
    if ask.get("kind") == "order" and len(words) <= 5 and "?" not in t:
        order = dict(ask.get("order") or {})
        missing = ask.get("missing")
        if missing == "city":
            order |= place_of(t)
        elif missing == "what":
            order["what"] = usual_category(t)
        elif missing == "area":
            order["area"] = t.strip(" .") if not t.islower() else t.strip(" .").title()
        else:
            return None
        return Call("start_research", {"order": order, "answer": True})
    if ask.get("kind") in ("rows", "which"):
        shown = (last.get("shown") or {}).get("rows")
        refs = references(t, shown)
        if refs and refs != "which":
            return Call(ask.get("action") or "reject", {"rows": refs})
    return None


# ---- the whole message -----------------------------------------------------------------------------------------

def read(text: str, state: workflow.State | None = None, last: dict[str, Any] | None = None) -> Call | None:
    """One tool call for the message, or None if only the model can read it."""
    last = last or {}
    t = text.strip()
    if not t:
        return None
    if call := _button(t):
        return call
    if stage := stage_command(t):
        return Call("run_stage", {"stage": stage})
    if call := _answer(t, last):
        return call
    shown = (last.get("shown") or {}).get("rows")
    if (verb := re.match(r"^(?:please\s+|yes[ ,]*)?(approve|send|push|forward|reject|remove|delete|drop|skip)\b", t, re.I)) \
            and _ORDINAL_WORDS.search(t) and not re.search(r"\ball\b", t, re.I):
        refs = references(t, shown)
        tool = "reject" if verb.group(1).lower() in ("reject", "remove", "delete", "drop", "skip") else "approve"
        if refs:
            return Call(tool, {"rows": refs})
    if decision := intent.classify(t):
        d = decision.intent
        if d == "approve_all":
            return Call("approve", {"batch": decision.batch} if decision.batch else {"rows": "all"})
        if d == "approve_selected":
            if decision.only:
                return Call("approve", {"only": decision.only})
            refs = references(t, shown)
            return Call("approve", {"rows": refs if refs else decision.rows})
        if d == "reject":
            if decision.everything:
                return Call("reject", {"rows": "all"})
            refs = references(t, shown)
            return Call("reject", {"rows": refs if refs else decision.rows})
        if d == "send_to_outreach":
            return Call("send_to_outreach", {})
        if d == "show_ready":
            return Call("show_ready", {})
        if d == "cancel":
            return Call("cancel", {})
        if d == "not_now":
            return Call("send_to_outreach", {"answer": "not_now"})
        if d == "confirm":
            return Call("approve", {"rows": "all", "confirm": True})
    if call := _question(t):
        return call
    if place := same_elsewhere(t):
        return Call("widen_area", {"mode": "place", "area": place})
    order = from_message(t)
    if order is not None:
        return Call("start_research", {"order": order})
    if is_research_question(t):
        return Call("answer_question", {"question": t})
    return None


_ASKS = re.compile(r"(?i)^(?:who|whom|whose|what|which|when|where|why|how\s+(?:many|much|big|large|old|long|far|do|does|did|is|are)|"
                   r"is|are|was|were|does|do|did|name|tell\s+me|explain|compare|summari[sz]e)\b")
# Words that are about this tool's own workflow: a question with them is about a run, not about the world.
_OWN_WORDS = re.compile(r"(?i)\b(?:run|runs|verify|verified|unverified|review|discover|outreach|approve|approved|reject|rejected|"
                        r"batch|batches|row|rows|lead|leads|candidates?|sent|ready|search(?:es)?|funnel|stage|step|you|your|"
                        r"this|these|those|them|it|here|next|now|i|my|mine|we|our|searched|lately)\b")


def is_research_question(text: str) -> bool:
    """A plain question about the world ("who are the largest cement producers in Brazil?"), which is answered from
    pages fetched now, with their sources. Questions about the run or the tool itself are not."""
    t = text.strip()
    if len(t) < 12 or len(t) > 300 or len(t.split()) < 4:
        return False
    return bool(_ASKS.match(t)) and not _OWN_WORDS.search(t)


def is_complete(order: dict[str, Any]) -> bool:
    return complete(order)
