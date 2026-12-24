"""What an approval message in the chat means. The words are read to one small validated structure, and then
CODE does the work: this module never sends anything, and neither does the model.

Fixed rules read the common phrases first (so a rate limit or a missing model never stops "approve all");
the model reads the rest and fills the same structure, which is validated the same way.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

Intent = Literal[
    "research", "approve_all", "approve_selected", "reject", "send_to_outreach", "show_ready", "cancel",
    "change_count", "question", "not_now", "confirm",
]
APPROVAL_INTENTS = ("approve_all", "approve_selected", "reject", "send_to_outreach", "show_ready", "cancel", "not_now",
                    "confirm")

NOTHING_WAITING = "Nothing is waiting for approval. Ask me to research something first."
ASK = ("Do you want me to send the ready leads to the Outreach Agent? Nothing is sent until you say "
       "\"approve all verified\" or click Approve and send.")


class Decision(BaseModel):
    """What the owner asked for about the run that is waiting. Row numbers are the Review table's, from 1."""

    intent: Literal["approve_all", "approve_selected", "reject", "send_to_outreach", "show_ready", "cancel", "not_now",
                    "confirm"]
    rows: list[int] = Field(default_factory=list, max_length=100)
    only: Literal["email", "phone"] | None = None  # "send only the ones with email"
    everything: bool = False  # "reject all"
    batch: int | None = Field(default=None, ge=1, le=100)  # "approve batch 2": only that batch of a large run
    by: Literal["code", "model"] = "code"  # who asked, for the audit log


_ORDINALS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5,
    "sixth": 6, "6th": 6, "seventh": 7, "7th": 7, "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
}
_APPROVE = r"(?:approve|send|push|forward|ok|okay|yes|confirm|go ahead)"
_REF = re.compile(r"\b(?:\d{1,3}(?:st|nd|rd|th)?|" + "|".join(k for k in _ORDINALS if k[0].isalpha()) + r"|last)\b")
APPROVAL_WORD = re.compile(
    r"\b(approve[ds]?|send(?:ing)?|push|forward|outreach|go ahead|reject|ready to send)\b", re.I
)


def _clean(text: str) -> str:
    text = re.sub(r"[^\w\s,#'&./-]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip(" .,!?")


def rows_in(text: str) -> list[int]:
    """Row numbers named in the text: "1, 3 and 5", "row 2", "the third one". Order kept, repeats dropped."""
    found: list[int] = []
    for match in _REF.finditer(text):
        word = match.group(0)
        number = -1 if word == "last" else _ORDINALS.get(word) or int(re.sub(r"\D", "", word))
        if number not in found:
            found.append(number)
    return found


def classify(text: str) -> Decision | None:
    """The owner's approval message as a Decision, or None if it is not about approving, rejecting or sending."""
    t = _clean(text)
    if not t or len(t) > 140:
        return None
    if re.fullmatch(r"(?:please )?(?:cancel|abort|discard|stop)(?: it| this| that| the run| the search| everything| all)?", t):
        return Decision(intent="cancel")
    if re.fullmatch(r"(?:not now|later|no|no thanks|not yet|wait|hold on|hold|don'?t send|do not send|dont send)(?: .{0,20})?", t):
        return Decision(intent="not_now")
    if re.match(r"(?:show|list|what'?s|what is|what are|which|how many)\b.*\bready\b", t) or t in ("ready", "ready?"):
        return Decision(intent="show_ready")
    if m := re.match(r"(?:please )?(?:reject|remove|delete|drop|discard|skip|exclude)\b(.*)", t):
        rest = m.group(1)
        if re.search(r"\ball\b|\beverything\b", rest):
            return Decision(intent="reject", everything=True)
        if rows := rows_in(rest):
            return Decision(intent="reject", rows=rows)
        return None
    if m := re.fullmatch(r"(?:yes[ ,]*)?(?:please )?(?:approve|send|push|forward)(?: and send)? (?:the )?batch (?:number |no\.? ?|#)?(\d{1,3})"
                         r"(?: now| please| to (?:the )?outreach(?: agent)?)*", t):
        return Decision(intent="approve_all", batch=int(m.group(1)))
    if re.match(rf"(?:please )?(?:{_APPROVE})\b", t) and re.search(r"\bonly\b.*\b(email|phone)", t):
        return Decision(intent="approve_selected", only="email" if re.search(r"\bemail", t) else "phone")
    if re.match(rf"(?:yes[ ,]*)?(?:please )?(?:approve|send|push|forward)\b", t) and (rows := rows_in(t)):
        return Decision(intent="approve_selected", rows=rows)
    if re.fullmatch(
        r"(?:yes[ ,]*|ok[ ,]*|okay[ ,]*|sure[ ,]*|please )?(?:approve|send|go ahead|confirm|do it|proceed|push)"
        r"(?: all(?: verified| of them| leads)?| them(?: all)?| everything| it| the leads| verified| the verified ones)?"
        r"(?: now| please)?",
        t,
    ):
        return Decision(intent="approve_all")
    if re.fullmatch(r"(?:yes|yes please|yep|yeah|ok|okay|sure|confirm|go ahead|do it|proceed)", t):
        return Decision(intent="confirm")
    if "outreach" in t and re.search(r"\b(send|push|forward|pass|move|hand|deliver|share|ready)\b", t):
        return Decision(intent="send_to_outreach")
    return None
