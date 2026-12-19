"""The conversation script: greet, three questions, ask for a call.

Pure logic with no I/O: (state, message) -> what to say and do next.
Used when no AI key is saved. It never answers product questions: any question
from the lead goes to a human. The state names (trucks, tracking) are stored in
the database and shown by the dashboard, so they are kept although the questions changed.
"""
import re
from dataclasses import dataclass
from enum import StrEnum

from cargoflow_shared.agent_kit.guards import detect_triggers


class State(StrEnum):
    NEW = "new"
    TRUCKS = "trucks"
    TRACKING = "tracking"
    TIMING = "timing"
    CALL = "call"
    CALL_REQUESTED = "call_requested"
    HANDED_OFF = "handed_off"
    DECLINED = "declined"
    OPTED_OUT = "opted_out"


@dataclass(frozen=True)
class Turn:
    state: State
    replies: tuple[str, ...] = ()
    answer: tuple[str, str] | None = None
    handoff_reason: str | None = None


# TODO: have a native speaker review the Tamil text before real leads see it.
TEXT = {
    "en": {
        "greet": "Hi{name}, thanks for writing. I am Cargoflow's AI assistant. "
        "Three quick questions and I can point you the right way. Reply STOP at any time to opt out.",
        "trucks": "1. What would you like to ship?",
        "tracking": "2. From where to where?",
        "timing": "3. When would you like to start?",
        "call": "Thank you. Can we call you in the next 5 minutes to set up a demo?",
        "call_again": "Sorry, I didn't get that. Can we call you to set up a demo? Please reply YES or NO.",
        "call_yes": "Great, someone from Cargoflow will call you shortly.",
        "call_no": "No problem. Message us here whenever you are ready.",
        "person": "Sure, I am passing you to a person from our team. They will reply here.",
        "question": "Good question. I am passing this to a person from our team so you get a correct answer.",
        "opt_out": "You have been unsubscribed and won't get more messages from us. Reply START to opt back in.",
        "followup": "Just checking in, in case you missed this. Reply STOP if you'd rather not hear from us.",
    },
    "ta": {
        "greet": "வணக்கம்{name}, எழுதியதற்கு நன்றி. நான் Cargoflow-வின் AI உதவியாளர். "
        "மூன்று சிறிய கேள்விகள் கேட்கிறேன். செய்திகளை நிறுத்த எப்போது வேண்டுமானாலும் STOP என்று அனுப்பவும்.",
        "trucks": "1. நீங்கள் என்ன பொருட்களை அனுப்ப விரும்புகிறீர்கள்?",
        "tracking": "2. எங்கிருந்து எங்கே அனுப்ப வேண்டும்?",
        "timing": "3. எப்போது தொடங்க விரும்புகிறீர்கள்?",
        "call": "நன்றி. டெமோ ஏற்பாடு செய்ய அடுத்த 5 நிமிடங்களில் உங்களை அழைக்கலாமா?",
        "call_again": "மன்னிக்கவும், புரியவில்லை. டெமோவிற்காக உங்களை அழைக்கலாமா? ஆம் அல்லது வேண்டாம் என்று பதிலளிக்கவும்.",
        "call_yes": "நல்லது, Cargoflow-விலிருந்து விரைவில் உங்களை அழைப்பார்கள்.",
        "call_no": "பரவாயில்லை. நீங்கள் தயாராகும்போது இங்கே செய்தி அனுப்புங்கள்.",
        "person": "சரி, எங்கள் குழுவில் ஒருவரிடம் உங்களை இணைக்கிறேன். அவர்கள் இங்கே பதிலளிப்பார்கள்.",
        "question": "நல்ல கேள்வி. சரியான பதில் கிடைக்க இதை எங்கள் குழுவில் ஒருவரிடம் அனுப்புகிறேன்.",
        "opt_out": "உங்கள் சந்தா நிறுத்தப்பட்டது. மீண்டும் தொடங்க START என்று அனுப்பவும்.",
        "followup": "நீங்கள் இதைத் தவறவிட்டிருக்கலாம் என்பதால் நினைவூட்டுகிறோம். செய்திகள் வேண்டாம் என்றால் STOP என்று அனுப்பவும்.",
    },
}

OPT_OUT = {"stop", "unsubscribe", "opt out", "optout", "நிறுத்து", "நிறுத்துங்கள்"}
OPT_IN = {"start"}
PERSON = re.compile(
    r"\b(talk|speak|chat)\s+(to|with)\s+(a\s+|an\s+)?(real\s+)?(person|human|someone|somebody|agent)\b"
    r"|\breal person\b|^(human|person)$|ஒருவரிடம் பேச|ஆளிடம் பேச"
)
NO = re.compile(r"^(no|nope|not now|later|don'?t|do not|வேண்டாம்|இல்லை)(\s|$)")
YES = re.compile(r"^(yes|yeah|yep|ya|y|ok|okay|sure|call me|please call|ஆம்|ஆமாம்|சரி)(\s|$)")

ANSWER_KEYS = {"trucks": "requirement", "tracking": "route", "timing": "timeline"}
# "asks_person" is left to PERSON above: the shared pattern would also catch "call me".
ESCALATE = ("asks_price", "asks_demo", "asks_contract", "upset")

QUESTIONS = {
    State.TRUCKS: State.TRACKING,
    State.TRACKING: State.TIMING,
    State.TIMING: State.CALL,
}


def unsupported_turn(state: State, lang: str) -> Turn:
    """A voice note, photo or anything else the script cannot read goes to a human."""
    if state in (State.OPTED_OUT, State.HANDED_OFF):
        return Turn(state)
    return Turn(State.HANDED_OFF, (TEXT[lang]["person"],), handoff_reason="unsupported_message")


def followup_message(state: State, lang: str) -> str:
    """A nudge plus the question the lead has not answered yet."""
    return TEXT[lang]["followup"] + "\n\n" + TEXT[lang][state]


def is_opt_out(text: str) -> bool:
    return _clean(text) in OPT_OUT


def detect_language(text: str, current: str = "en") -> str:
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    # A short "ok" or a place name does not mean they switched; a sentence does.
    return "en" if len(re.findall(r"[A-Za-z]{2,}", text)) >= 3 else current


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[.,!;:]+", " ", text.lower().replace("’", "'")).split())


FROM_AD = {"en": "You showed interest in {topic}.", "ta": "{topic} பற்றி நீங்கள் ஆர்வம் காட்டினீர்கள்."}


def introduction(lang: str, name: str | None, topic: str | None, known: dict, approved: str | None = None) -> Turn:
    """The first message to a lead another agent sent us. It skips what that agent already learned."""
    t = TEXT[lang]
    first = f" {name.split()[0]}" if name and name.split() else ""
    state = State.TRUCKS
    if known.get("requirement"):
        state = State.TRACKING
    greeting = (approved or t["greet"]).replace("{name}", first)
    if topic:
        greeting = f"{greeting} {FROM_AD[lang].format(topic=topic)}"
    return Turn(state, (greeting, t[state]))


def next_turn(state: State, text: str, lang: str, name: str | None = None) -> Turn:
    t = TEXT[lang]
    clean = _clean(text)

    def greet() -> Turn:
        first = f" {name.split()[0]}" if name and name.split() else ""
        return Turn(State.TRUCKS, (t["greet"].format(name=first), t["trucks"]))

    if state == State.OPTED_OUT:
        return greet() if clean in OPT_IN else Turn(state)
    if clean in OPT_OUT:
        return Turn(State.OPTED_OUT, (t["opt_out"],))
    if state == State.HANDED_OFF:
        return Turn(state)  # a human owns the chat now
    if PERSON.search(clean):
        return Turn(State.HANDED_OFF, (t["person"],), handoff_reason="asked_for_person")
    if found := [x for x in detect_triggers(text) if x in ESCALATE]:
        key = "person" if found[0] == "upset" else "question"
        return Turn(State.HANDED_OFF, (t[key],), handoff_reason=found[0])
    if state == State.NEW:
        return greet()
    if "?" in text:
        return Turn(State.HANDED_OFF, (t["question"],), handoff_reason="question")
    if state in QUESTIONS:
        if not clean:
            return Turn(state, (t[state],))
        following = QUESTIONS[state]
        return Turn(following, (t[following],), answer=(ANSWER_KEYS[state], text.strip()))
    if state == State.CALL:
        if NO.search(clean):
            return Turn(State.DECLINED, (t["call_no"],))
        if YES.search(clean):
            return Turn(State.CALL_REQUESTED, (t["call_yes"],))
        return Turn(state, (t["call_again"],))
    if state == State.DECLINED and YES.search(clean):
        return Turn(State.CALL_REQUESTED, (t["call_yes"],))
    return Turn(state)
