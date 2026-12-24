"""The small words of a request: how many, whether a ranking is wanted, and verbs typed in a hurry.

"find the topest 100 hospital in <country>" asks for 100, ranked, of hospitals, in that country. This module reads the
number however it is written ("100", "a hundred", "50 to 100", "2k", "as many as possible"), the ranking word
however it is spelt, and mends a mistyped verb, then hands back the rest of the sentence for app/brief.py.
Fixed rules only: no model, no network.
"""

import re
from dataclasses import dataclass
from difflib import get_close_matches

VERBS = ("find", "search", "list", "show", "check", "collect", "get", "gather", "fetch", "compile", "pull", "locate",
         "lookup", "identify", "discover")
_POLITE = re.compile(r"^(?:\s*(?:please|pls|plz|kindly|hey|hi|hello|ok|okay|can you|could you|would you|will you|"
                     r"i want you to|i need you to|i would like you to|i'd like you to|help me(?: to)?|now)\b[\s,]*)+", re.I)

# The word typed -> what kind of ranking it asks for.
RANKING = {
    "top": "top", "topmost": "top", "toppest": "top", "topest": "top", "tops": "top", "top-rated": "top",
    "top-ranked": "top", "highest-rated": "top", "highest-ranked": "top", "best-rated": "top",
    "best": "best", "bestest": "best", "finest": "best", "greatest": "best",
    "largest": "largest", "biggest": "largest", "major": "largest",
    "leading": "leading", "foremost": "leading", "premier": "leading", "highest": "leading",
}
_RANK_PAIRS = re.compile(r"\b(top|best|highest)[ -](rated|ranked)\b", re.I)
_NOT_RANKING = frozenset({"topic", "topics", "topical", "leasing", "lending", "bets", "tips", "tops", "tap", "taps"})

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_SCALES = {"hundred": 100, "thousand": 1000, "dozen": 12}
_AS_MANY = re.compile(
    r"\bas\s+many(?P<mid>(?:\s+[\w-]+){0,4}?)\s+as\s+(?:possible|you\s+can(?:\s+find)?|there\s+are|available)\b"
    r"|\b(?:the\s+)?(?:maximum|max)\s+(?:number|amount)\s+of\b|\b(?:the\s+)?maximum\b|\bevery(?:\s+single)?\b"
    r"|\ball(?:\s+of)?(?:\s+the)?\b(?=\s+\w)",
    re.I,
)
_RANGE = re.compile(r"\b(?:between\s+|from\s+)?(\d+)\s*(?:to|and|-|–|—|upto|up\s+to)\s*(\d+)\b", re.I)
_ALONE = re.compile(r"(?<![\w.,/-])(\d+)(?![\w/-]|[.,]\d)")
_AFTER = re.compile(r"[,;(]?\s*\b(?:limit(?:ed)?(?:\s+(?:to|of))?|max(?:imum)?(?:\s+of)?|up\s*to|upto|only|just|at\s+most)\s+(\d+)\b\)?"
                    r"|[,;(]\s*(\d+)\s*(?:of\s+them|results?|rows?|leads?|entries|records|in\s+total|total)?\s*\)?\s*$", re.I)


@dataclass
class Amount:
    """How many were asked for. `limit` None with `as_many` False means no number was given."""

    limit: int | None = None
    at_least: int | None = None  # the low end of "50 to 100"
    as_many: bool = False


def _digits(text: str) -> str:
    """ "1,000" -> "1000", "2k" -> "2000": only numbers written with a thousands mark or a k."""
    text = re.sub(r"(?<![\w.])(\d{1,3}(?:,\d{3})+)(?![\w.])", lambda m: m.group(1).replace(",", ""), text)
    return re.sub(r"(?<![\w.])(\d+)\s?k\b", lambda m: str(int(m.group(1)) * 1000), text, flags=re.I)


def number_words(text: str) -> str:
    """Numbers written as words become digits: "a hundred" -> "100", "one hundred and fifty" -> "150"."""
    tokens = text.split()
    out: list[str] = []
    i = 0
    while i < len(tokens):
        total, current, used, j = 0, 0, 0, i
        while j < len(tokens):
            word = tokens[j].lower().strip(",")
            if word in _UNITS:
                current += _UNITS[word]
            elif word in _TENS:
                current += _TENS[word]
            elif "-" in word and all(p in _UNITS or p in _TENS for p in word.split("-")):
                current += sum(_UNITS.get(p, 0) + _TENS.get(p, 0) for p in word.split("-"))
            elif word in _SCALES:
                current = max(current, 1) * _SCALES[word]
                if _SCALES[word] >= 1000:
                    total, current = total + current, 0
            elif word in ("a", "an") and j + 1 < len(tokens) and tokens[j + 1].lower().strip(",") in _SCALES:
                current += 0  # "a hundred": the scale itself counts as one
            elif word == "and" and used and j + 1 < len(tokens) and tokens[j + 1].lower().strip(",") in {**_UNITS, **_TENS}:
                pass
            else:
                break
            used += 1
            j += 1
        words_used = [t.lower().strip(",") for t in tokens[i:j]]
        if used and any(w in _SCALES or w in _TENS or w in _UNITS for w in words_used) and words_used != ["one"] \
                and not all(w in ("a", "an", "and") for w in words_used):
            out.append(str(total + current))
            i = j
        else:
            out.append(tokens[i])
            i += 1
    return " ".join(out)


def amount(head: str, tail: str = "") -> tuple[Amount, str, str]:
    """(how many, the head without those words, the tail without them). `head` is the part of the request
    before its place; a number there is the count. After the place only "limit 75" or "(75)" is one."""
    found = Amount()
    head = number_words(_digits(head))
    if match := _AS_MANY.search(head):
        found.as_many = True
        head = head[: match.start()] + (match.groupdict().get("mid") or " ") + head[match.end():]
    if match := _RANGE.search(head):
        low, high = sorted((int(match.group(1)), int(match.group(2))))
        if high > 0:
            found.limit, found.at_least = high, low
        head = head[: match.start()] + " " + head[match.end():]
    elif match := _ALONE.search(head):
        if int(match.group(1)) > 0:
            found.limit = int(match.group(1))
        head = head[: match.start()] + " " + head[match.end():]
    tail = number_words(_digits(tail)) if tail else tail
    if tail and (match := _AFTER.search(tail)):
        value = int(match.group(1) or match.group(2))
        if found.limit is None and value > 0:
            found.limit = value
        tail = (tail[: match.start()] + " " + tail[match.end():]).strip()
    if found.limit is not None:
        found.as_many = False  # a number was given: it is the one that counts
    return found, " ".join(head.split()), " ".join(tail.split())


def ranking(head: str) -> tuple[str | None, str]:
    """(top | best | largest | leading | None, the head without the ranking word)."""
    if pair := _RANK_PAIRS.search(head):
        return "top", " ".join((head[: pair.start()] + " " + head[pair.end():]).split())
    words = head.split()
    for i, raw in enumerate(words):
        word = raw.lower().strip(".,!")
        kind = RANKING.get(word)
        if kind is None and len(word) >= 6 and word not in _NOT_RANKING and word.isalpha():
            close = get_close_matches(word, [w for w in RANKING if w[0] == word[0]], n=1, cutoff=0.88)
            kind = RANKING[close[0]] if close else None
        if kind is None:
            continue
        rest = words[:i] + words[i + 1:]
        if rest and rest[max(i - 1, 0)].lower() == "the" and i > 0:
            rest.pop(i - 1)
        return kind, " ".join(rest)
    return None, head


def _missing_letters(typed: str, word: str) -> bool:
    """True if `typed` is `word` with one or two letters left out, or with its letters in another order."""
    if sorted(typed) == sorted(word):
        return True
    if not 1 <= len(word) - len(typed) <= 2:
        return False
    letters = iter(word)
    return all(c in letters for c in typed)


def mend_verb(text: str) -> str:
    """ "fnd hospitals in Peru" -> "find hospitals in Peru". Only the first word, and only when it is a verb with a
    letter left out or two letters swapped: "fund managers" and "fine dining" are left alone."""
    lead = _POLITE.match(text)
    start = lead.end() if lead else 0
    first = re.match(r"[A-Za-z]{3,9}\b", text[start:])
    if not first:
        return text
    word = first.group(0).lower()
    if word in VERBS or word in ("look", "need", "want", "give"):
        return text
    verb = next((v for v in VERBS if v[0] == word[0] and _missing_letters(word, v)), None)
    return text if verb is None else text[:start] + verb + text[start + len(word):]


def _swapped(typed: str, word: str) -> bool:
    """True if `typed` is `word` with two letters swapped, at most one letter apart ("hostipal" is "hospital")."""
    if len(typed) != len(word):
        return False
    diff = [i for i, (a, b) in enumerate(zip(typed, word)) if a != b]
    return len(diff) == 2 and diff[1] - diff[0] <= 2 and typed[diff[0]] == word[diff[1]] and typed[diff[1]] == word[diff[0]]


def mend_word(word: str, vocabulary: frozenset[str]) -> str:
    """A mistyped kind of organisation, when it is one letter short of or off a word the service knows
    ("hospitl" -> "hospital"), or has two letters swapped ("hostipal"). A longer word is never shortened:
    "hostel" is not "hotel"."""
    low = word.lower()
    if len(low) < 5 or low in vocabulary or not low.isalpha():
        return word
    if swapped := next((v for v in sorted(vocabulary) if v[0] == low[0] and _swapped(low, v)), None):
        return swapped
    options = [v for v in vocabulary if v[0] == low[0] and len(v) >= len(low) and len(v) - len(low) <= 2]
    close = get_close_matches(low, options, n=1, cutoff=0.86)
    return close[0] if close else word


# Words ending in "ics" and the like that are not plurals, and kinds that have no plural.
_NOT_PLURAL = ("logistics", "electronics", "plastics", "physics", "ceramics", "graphics", "robotics", "analytics")
_NO_PLURAL = frozenset({"equipment", "staff", "media", "data", "furniture", "insurance", "software", "hardware",
                        "machinery", "jewellery", "jewelry", "estate", "housing", "banking", "care", "transport"})


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if word.endswith("s") and not word.endswith((*_NOT_PLURAL, "ss", "us", "is")):
        return word[:-1]
    return word


def plural(word: str) -> str:
    low = word.lower()
    if not low.isalpha() or low in _NO_PLURAL or low.endswith(("ing", "ware", *_NOT_PLURAL)) or len(low) < 3:
        return word
    if low.endswith("y") and low[-2:-1] not in "aeiou":
        return word[:-1] + "ies"
    if low.endswith(("ch", "sh", "x", "ss")):
        return word + "es"
    return word if low.endswith("s") else word + "s"
