"""A search brief: what kind of organisation the owner wants, where, how many, and how to read one from a message.

Any kind of organisation, anywhere. A place is used as the owner typed it; a country is recognised by its name in
any language (app/geo.py) so that phone numbers and compliance notes can follow it. Nothing here is a list of
places that may be searched.
"""

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import geo, request

MAX_WEBSITES = 20
# Words that say nothing about the kind of organisation, so a search for them alone would match anything.
TOO_GENERAL = frozenset(
    {
        "company",
        "companies",
        "business",
        "businesses",
        "organisation",
        "organisations",
        "organization",
        "organizations",
        "lead",
        "leads",
        "firm",
        "firms",
        "them",
        "it",
        "these",
        "those",
    }
)
Ranking = Literal["top", "best", "largest", "leading"]


class SearchBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 32 characters is the width of the business_type column.
    what: str = Field(min_length=3, max_length=32)
    exclude: list[str] = Field(default_factory=list, max_length=10)
    websites: list[str] = Field(default_factory=list, max_length=MAX_WEBSITES)
    limit: int | None = Field(default=None, ge=1)
    # A neighbourhood, landmark or locality inside the place. Websites are checked for it by name, and by
    # distance when its position is known.
    area: str | None = Field(default=None, max_length=64)
    # Neighbouring areas searched together with `area` ("search nearby areas"). A website may mention any of them.
    also_areas: list[str] = Field(default_factory=list, max_length=6)
    # Only save organisations for which these are known.
    require: list[Literal["website", "email", "phone", "contact"]] = Field(default_factory=list)  # "contact": an email or a phone
    # The country, as a two-letter code, when the owner named one or the place was looked up. Used to read phone
    # numbers and to choose the compliance note. It never limits where a search may run.
    country: str | None = Field(default=None, min_length=2, max_length=2)
    region: str | None = Field(default=None, max_length=64)  # the state or province, when the place was looked up
    world: bool = False  # "in the world": no place at all
    ranking: Ranking | None = None  # "top", "best", "largest", "leading": a published ranking is looked for
    radius_km: float | None = Field(default=None, gt=0, le=500)
    centre: list[float] | None = Field(default=None, min_length=2, max_length=2)  # [lat, lon] of `area`
    # The kind of organisation in the place's own language(s), for searching and for reading local websites.
    local_terms: list[str] = Field(default_factory=list, max_length=8)
    language: str | None = Field(default=None, max_length=12)  # the owner's language
    asked: int | None = Field(default=None, ge=1)  # what the owner asked for, when it is more than one run holds
    at_least: int | None = Field(default=None, ge=1)  # the low end of "50 to 100"
    as_many: bool = False
    continues: int | None = Field(default=None, ge=1)  # the run this one carries on from
    # Words the owner mistyped that were read as another word: [{"typed": "hostipal", "used": "hospitals"}]. Shown in the title.
    corrected: list[dict[str, str]] = Field(default_factory=list, max_length=4)

    @field_validator("what")
    @classmethod
    def _specific(cls, value: str) -> str:
        value = " ".join(value.split()).casefold()
        if len(value) < 3 or value in TOO_GENERAL:
            raise ValueError("Say which kind of organisation, such as colleges, hospitals or hotels.")
        return value

    @field_validator("also_areas")
    @classmethod
    def _areas(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(a for value in values if (a := " ".join(value.split())[:64])))

    @field_validator("exclude")
    @classmethod
    def _words(cls, values: list[str]) -> list[str]:
        return [v for value in values if (v := " ".join(value.split()).casefold())]

    @field_validator("local_terms")
    @classmethod
    def _terms(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(v for value in values if 2 <= len(v := " ".join(str(value).split()).casefold()) <= 48))

    @field_validator("country")
    @classmethod
    def _code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        code = value.strip().upper()
        if geo.country_name(code) is None:
            raise ValueError(f"{value[:8]!r} is not a country code")
        return code

    @field_validator("websites")
    @classmethod
    def _urls(cls, values: list[str]) -> list[str]:
        urls = []
        for value in values:
            value = value.strip()
            if not value:
                continue
            url = value if "://" in value else f"https://{value}"
            if not re.fullmatch(r"https?://[^\s/]+\.[^\s]+", url):
                raise ValueError(f"{value[:80]!r} is not a website address")
            urls.append(url)
        return list(dict.fromkeys(urls))

    def places(self, place: str | None) -> list[str]:
        """Every name of where this search is: the place, the area, the region and the country."""
        names = [place, self.area, *self.also_areas, self.region, geo.country_name(self.country)]
        return [n for n in dict.fromkeys(names) if n]


# The keys of an order (the chat's dictionary for a search) that belong in a brief.
BRIEF_KEYS = (
    "what", "exclude", "websites", "limit", "area", "also_areas", "require", "country", "region", "world", "ranking",
    "radius_km", "centre", "local_terms", "language", "asked", "at_least", "as_many", "continues", "corrected",
)

_URL = re.compile(r"(?:https?://|www\.)[^\s,;<>\"']+", re.I)
_VERB = (r"^\s*(?:(?:please|pls|kindly)\s+)?"
         r"(?:find|search(?:\s+for)?|look(?:ing)?\s+for|look\s+up|lookup|list|check|show|locate|identify|discover)\s+(?:me\s+)?")
# Verbs that also start ordinary talk ("I need help"): an order only when a place follows.
_SOFT_VERB = (r"^\s*(?:(?:please|pls|kindly)\s+)?"
              r"(?:get|give|collect|gather|fetch|compile|pull|i\s+need|i\s+want|we\s+need|we\s+want|need|want)\s+(?:me\s+|us\s+)?")
_WHERE = r"(?:(?P<near>in|near|around))\s+(?P<place>[^\s,;:!?][^;:!?]*?)"
_PLACE = rf"(?:\s+{_WHERE})?"
_TAIL = r"(?:\s+(?:excluding|except|without|but\s+not)\s+(?P<exclude>.+?))?[\s.?!:]*$"
_ORDER = re.compile(_VERB + r"(?P<what>[^:\s].*?)" + _PLACE + _TAIL, re.I)
_SOFT = re.compile(_SOFT_VERB + r"(?P<what>[^:\s].*?)\s+" + _WHERE + _TAIL, re.I)
# "find near the old harbour": a place and no kind of organisation, which is asked for.
_PLACE_ONLY = re.compile(_VERB + r"(?:(?:something|anything)\s+)?" + _WHERE + _TAIL, re.I)
_FIRST_PLACE = re.compile(r"\s(?:in|near|around)\s", re.I)
_RADIUS = re.compile(r"\bwithin\s+(?:a\s+)?(\d+(?:\.\d+)?)\s*-?\s*(km|kms|kilomet(?:er|re)s?|mi|miles?)(?:\s+radius)?\s+(?:of|from|around)\b", re.I)
_NEAR_WORDS = re.compile(r"\b(?:close\s+to|nearby|next\s+to|in\s+and\s+around|in\s+the\s+vicinity\s+of|not\s+far\s+from)\b", re.I)
_IN_WORDS = re.compile(r"\b(?:all\s+over|all\s+across|across|throughout|anywhere\s+in|everywhere\s+in)\b", re.I)
_EVERYWHERE = re.compile(r"[\s,]+(?:worldwide|world\s*wide|globally|internationally)\b", re.I)
_PLACE_TAIL = re.compile(r"[\s,]+(?:please|pls|plz|for\s+me|for\s+us|asap|right\s+now|now|today|thanks|thank\s+you)[\s.!]*$", re.I)
_ARTICLES = re.compile(r"^(?:(?:the|some|any|a\s+few|few|several|various|a|an)\s+)+", re.I)
_LIST_OF = re.compile(r"^(?:(?:a\s+)?(?:list|lists|names?|details|directory)\s+of\s+)", re.I)


def websites_in(text: str) -> list[str]:
    return [u.rstrip(".)") for u in _URL.findall(text)]


def _named(part: str) -> str:
    """A place as it is written: typed in lower case ("guindy") it is given its capitals, otherwise kept as typed."""
    part = part.strip(" .")
    return part.title() if part.islower() else part


def place_of(text: str, near: bool = False) -> dict[str, Any]:
    """ "<area>, <city>" is an area and a place; "<city>" a place; "<city>, <country>" a place and its country;
    "Germany" a country; "the world" no place at all. With `near`, a single name is an area whose place is unknown."""
    cleaned = _PLACE_TAIL.sub("", " ".join(text.split())).strip(" .,")
    if not cleaned:
        return {}
    if geo.is_everywhere(cleaned):
        return {"world": True}
    parts = [_named(p) for p in re.split(r",|\s+in\s+", cleaned) if p.strip(" .")]
    found: dict[str, Any] = {}
    if len(parts) > 1 and (code := geo.country_code(parts[-1], typos=True)):
        found["country"] = code
        parts.pop()
    if len(parts) == 1:
        code = None if found else geo.country_code(parts[0], typos=True)
        if code:
            return {"city": geo.country_name(code), "country": code}
        return ({"area": parts[0]} if near else {"city": parts[0]}) | found
    return {"area": ", ".join(parts[:-1]), "city": parts[-1]} | found


_REQ_WORD = (r"(?:web\s?sites?|e-?mails?|phones?|contacts?(?:\s+(?:details?|info(?:rmation)?|numbers?))?)")
_REQUIRE = re.compile(
    r"\s+(?:that\s+have|having|with)\s+(?:a\s+|an\s+|public\s+)?(" + _REQ_WORD +
    r"(?:\s+(?:numbers?|address(?:es)?))?(?:\s*(?:and|or|,)\s*(?:a\s+)?" + _REQ_WORD +
    r"(?:\s+(?:numbers?|address(?:es)?))?)*)(?=[\s.?!]*$|\s+(?:in|near|around|within)\s)",
    re.I,
)


def requirements_in(text: str) -> list[str]:
    """ "with phone numbers and website" -> ["website", "phone"]; "with contact" -> ["contact"] (an email or a phone).
    These are filters on the rows, never part of the kind of organisation or of the place."""
    match = _REQUIRE.search(text)
    said = match[1].casefold() if match else ""
    names = [name for name, word in (("website", "site"), ("email", "mail"), ("phone", "phone"), ("contact", "contact"))
             if word in said]
    if re.search(r"\bor\b", said) and "email" in names and "phone" in names:  # "with email or phone": either will do
        names = [n for n in names if n not in ("email", "phone")] + ["contact"]
    return names


def tidy_place(text: str) -> tuple[str, list[str]]:
    """(the place without filter words, the filters that were in it). "Tamilnadu With Contact" is the place
    "Tamilnadu" and the filter ["contact"]. Used wherever a place arrives, so a model's reading of the message cannot
    put "with contact" into the place either."""
    padded = f" {' '.join(text.split())}"
    found = requirements_in(padded)
    cleaned = " ".join(_REQUIRE.sub("", padded).split()).strip(" .,")
    return (cleaned or " ".join(text.split())), found


_COLLECT = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:collect|get|gather|fetch|compile|pull|give\s+me|i\s+(?:need|want))\s+(?:me\s+)?(?:the\s+)?"
    r"(?P<what>.+?)\s+(?P<word>data|details|information|info|lists?|contacts?)\s+"
    r"(?:for|of|on|about|in|near)\s+(?P<place>.+?)[\s.?!]*$"
)
_BARE = re.compile(
    r"(?i)^\s*(?P<what>(?!(?:what|how|who|whom|whose|where|when|why|which|is|are|was|were|do|does|did|can|could|would|will|"
    r"should|tell|show|hi|hello|hey|thanks|thank)\b)[^\W\d_][\w &/'’-]{2,40}?)\s+(?P<near>in|near|around)\s+"
    r"(?P<place>\w[\w .,'’-]*?)[\s.?!]*$"
)


def _as_order(text: str) -> str:
    """'collect the IT company data for the old town in Porto' and 'IT companies in Porto' read as an order."""
    # "collect the IT company data for Porto": only when something other than filler is left for the kind. In
    # "get me the contact list of hospitals in <place>" the part before "list" is "contact": not a kind, so the
    # ordinary rules read the whole phrase.
    if (match := _COLLECT.match(text)) and strip_filler(match["what"].strip())[0]:
        place = re.sub(r"(?i)\s+(?:in|of|at)\s+", ", ", match["place"].strip(), count=1)
        return f"find {match['what'].strip()} {match['word']} in {place}"  # the word stays: it says "a collection of"
    if not re.match(_VERB, text, re.I) and not re.match(_SOFT_VERB, text, re.I) and (match := _BARE.match(text)) \
            and len(match["what"].split()) <= 4:
        return f"find {match['what'].strip()} {match['near']} {match['place'].strip()}"
    return text


def org_words() -> frozenset[str]:
    """The configurable list of organisation words: app/org_words.json and RESEARCH_ORG_WORDS (comma-separated)."""
    listed = json.loads(Path(__file__).with_name("org_words.json").read_text(encoding="utf-8"))["words"]
    extra = os.environ.get("RESEARCH_ORG_WORDS", "").split(",")
    return frozenset(w.strip().lower() for w in (*listed, *extra) if w.strip().isalpha())


@lru_cache
def _vocabulary_of(extra: frozenset[str]) -> frozenset[str]:
    data = json.loads(Path(__file__).with_name("categories.json").read_text(encoding="utf-8"))
    words = {w for names in ([k, *v] for k, v in data.items()) for name in names for w in name.split()} | extra
    return frozenset(w for w in words if len(w) >= 5 and w.isalpha())


def _vocabulary() -> frozenset[str]:
    """Words for kinds of organisation the service knows. Used only to mend a typo and to find the kind in a phrase."""
    return _vocabulary_of(org_words())


def _is_kind(word: str) -> bool:
    """Whether a word names a kind of organisation, as typed or with one typo mended."""
    low = word.lower().strip(".,")
    if not low.isalpha():
        return False
    known = _vocabulary() | org_words()
    return low in known or request.singular(low) in known or request.mend_word(low, _vocabulary()) in known \
        or request.singular(request.mend_word(low, _vocabulary())) in known


@lru_cache
def _filler_config() -> dict[str, Any]:
    data = json.loads(Path(__file__).with_name("filler_words.json").read_text(encoding="utf-8"))
    extra = {w.strip().casefold() for w in os.environ.get("RESEARCH_FILLER_WORDS", "").split(",") if w.strip()}
    return {
        "trailing": frozenset(w.casefold() for w in data["trailing"]) | extra,
        "anywhere": frozenset(w.casefold() for w in data["anywhere"]),
        "leading": sorted((tuple(p.casefold().split()) for p in data["leading_phrases"]), key=len, reverse=True),
    }


# Joining words left at the front once a filler word before them is gone: "datos de hospitales" -> "hospitales".
_CONNECTORS = frozenset("of de des du del di dei da das do van von der die den het for on about and & or".split())


def strip_filler(text: str) -> tuple[str, list[str]]:
    """(the kind of organisation without the words that only ask for records, the words that were dropped).

    "hospital data" is hospitals, "list of hospitals" is hospitals, "datos de hospitales" is "hospitales"; but
    "data centres" keeps its "data", because an English filler word counts only at the end of the kind."""
    config = _filler_config()
    words = text.split()
    key = lambda w: w.casefold().strip(" ,.;:!?")  # noqa: E731
    removed: list[str] = []
    changed = True
    while words and changed:
        changed = False
        for phrase in config["leading"]:
            n = len(phrase)
            if len(words) > n and tuple(key(w) for w in words[:n]) == phrase:
                removed += words[:n]
                words = words[n:]
                changed = True
                break
    kept = []
    for word in words:
        if key(word) in config["anywhere"] and key(word) not in config["trailing"]:
            removed.append(word)
        else:
            kept.append(word)
    words = kept
    while len(words) > 1 and (key(words[-1]) in config["trailing"] or key(words[-1]) in _CONNECTORS):
        removed.append(words.pop())
    while removed and len(words) > 1 and key(words[0]) in _CONNECTORS:
        words.pop(0)
    if len(words) == 1 and key(words[0]) in config["trailing"] | config["anywhere"] | _CONNECTORS:
        removed += words
        words = []
    return " ".join(words), removed


def _kind(raw: str, many: bool, fixed: list[dict[str, str]] | None = None) -> str:
    """The kind of organisation as it will be searched: without "the", filler such as "data" or "a list of", typos
    mended, and in the plural when more than one was asked for. A mended word is added to `fixed` as {"typed", "used"}."""
    what = re.sub(r"(?i)\b(?:on|from|at)?\s*(?:these|this|the following)?\s*(?:web\s?sites?|links?)$", "", raw)
    what = " ".join(what.split()).strip(" ,.:")
    what = _LIST_OF.sub("", _ARTICLES.sub("", what))
    what = _ARTICLES.sub("", what).strip(" ,.:")
    what, dropped = strip_filler(what)
    many = many or bool(dropped)  # "hospital data" and "list of hospital" ask for a collection
    typed = what.split()
    words = [request.mend_word(w, _vocabulary()) for w in typed]
    if many and words:
        words[-1] = request.plural(words[-1])
    kind = " ".join(words).casefold()
    if fixed is not None:
        fixed.extend({"typed": t.casefold(), "used": u.casefold()} for t, u in zip(typed, words) if t.casefold() != u.casefold()
                     and request.singular(t.casefold()) != request.singular(u.casefold()))
    return kind


_INFO = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:collect|get|gather|fetch|compile|pull|find|show|give\s+me|list)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?"
    r"(?:information|info|details|data|lists?|contacts?)\s+(?:about|of|on|for)\s+(?:all\s+)?(?:the\s+)?(?P<rest>.+?)[\s.?!]*$"
)


def _info_form(text: str) -> str | None:
    """ "collect the information about the chennai hospital" -> "find hospital in chennai": the kind is the run of
    organisation words (typos allowed), the place is whatever else was said. None if no kind or no place can be found."""
    match = _INFO.match(text)
    if not match:
        return None
    rest = match["rest"]
    if re.search(r"\s(?:in|near|around|at)\s", f" {rest} ", re.I):
        return f"find {rest}"
    words = rest.split()
    at = [i for i, w in enumerate(words) if _is_kind(w)]
    if not at:
        return None
    last = at[-1]
    first = last
    while first > 0 and _is_kind(words[first - 1]):  # "dental clinic": a run of kind words
        first -= 1
    kind, place = words[first:last + 1], [*words[:first], *words[last + 1:]]
    if not place:
        return None
    return f"find {' '.join(kind)} in {' '.join(place)}"


def from_message(text: str) -> dict[str, Any] | None:
    """The arguments for a search, or None if the message is not an order to search."""
    websites = websites_in(text)
    require = requirements_in(text)
    plain = " ".join(_REQUIRE.sub("", _URL.sub(" ", text)).split())
    if not plain:
        return None
    plain = request.mend_verb(plain)
    radius = None
    if match := _RADIUS.search(plain):
        radius = round(float(match.group(1)) * (1.609 if match.group(2).lower().startswith("mi") else 1.0), 1)
        plain = plain[: match.start()] + "near" + plain[match.end():]
    plain = _IN_WORDS.sub("in", _NEAR_WORDS.sub("near", plain))
    everywhere = bool(_EVERYWHERE.search(" " + plain))
    if everywhere:
        plain = _EVERYWHERE.sub("", " " + plain).strip()
    # How many and whether a ranking is wanted are said before the place: "the top 100 hospitals in ...".
    info = _info_form(plain)  # "the information about the chennai hospital": a collection, so the kind is plural
    if info:
        plain = info
    cut = _FIRST_PLACE.search(plain)
    head, tail = (plain[: cut.start()], plain[cut.start():]) if cut else (plain, "")
    wanted, head, tail = request.amount(head, tail)
    rank, head = request.ranking(head)
    plain = _as_order(f"{head} {tail}".strip() if tail else head)

    match = _PLACE_ONLY.match(plain)
    if match and match["place"]:
        return place_of(match["place"], near=match["near"].lower() != "in")
    match = _ORDER.match(plain) or _SOFT.match(plain)
    if not match:
        return None
    many = bool((wanted.limit or 0) > 1 or wanted.as_many or rank or info)
    fixed: list[dict[str, str]] = []
    what = _kind(match["what"], many, fixed)
    if len(what) < 3 or what in TOO_GENERAL and not (match["place"] or websites):
        return None
    order: dict[str, Any] = {"what": what}
    if fixed:
        order["corrected"] = fixed[:4]
    if require:
        order["require"] = require
    if everywhere:
        order["world"] = True
    elif match["place"]:
        order |= place_of(match["place"], near=match["near"].lower() != "in")
    if radius and order.get("area"):
        order["radius_km"] = radius
    if wanted.limit:
        order["limit"] = wanted.limit
    if wanted.at_least and wanted.at_least != wanted.limit:
        order["at_least"] = wanted.at_least
    if wanted.as_many:
        order["as_many"] = True
    if rank:
        order["ranking"] = rank
    if match["exclude"]:
        order["exclude"] = [w.strip() for w in re.split(r",|\band\b", match["exclude"]) if w.strip()]
    if websites:
        order["websites"] = websites
    return order


def complete(order: dict[str, Any]) -> bool:
    return bool(order.get("what") and (order.get("city") or order.get("websites") or order.get("world")))


def from_conversation(said: list[str]) -> dict[str, Any] | None:
    """The order in the owner's last message, or an earlier unfinished order completed by it.
    "find hotels" then "the old town" then "Porto" is one search."""
    pending: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    for text in said:
        order = from_message(text)
        if order is None and pending is not None:
            answer = " ".join(text.split()).strip(" .?!")
            place = place_of(re.sub(r"(?i)^(?:it'?s\s+)?(?:in|near|around)\s+", "", answer))
            if not pending.get("city") and not pending.get("world") and len(answer) <= 60 and len(answer.split()) <= 6 \
                    and (place.get("city") or place.get("world")) and _could_be_a_place(answer):
                order = {**pending, **place}
            elif not pending.get("what") and 3 <= len(answer) <= 32 and len(answer.split()) <= 3:
                order = {**pending, "what": answer.casefold()}
        elif order is not None and pending is not None and not order.get("what"):
            order = {**pending, **order}
        pending = order if order is not None and not complete(order) else None
    return order


_TALK = frozenset("thanks thank ok okay yes no hello hi hey bye cool great nice fine sure please sorry what why how".split())


def _could_be_a_place(answer: str) -> bool:
    """A short answer that is a name, not small talk: "Lisbon", "in Nigeria", "the old town, Porto"."""
    words = re.findall(r"[^\W\d_]+", answer.casefold())
    return bool(words) and not any(w in _TALK for w in words) and "?" not in answer


# Vague or everyday phrases and the usual name of the category a website would use for itself.
_USUAL_CATEGORY = (
    (r"\b(?:tech(?:nical|nology)?|engineering)\s+(?:institutes?|colleges?|universit(?:y|ies)|campus(?:es)?|schools?)\b",
     "engineering colleges"),
    (r"\b(?:it|computer|software)\s+(?:institutes?|training\s+(?:institutes?|centres?|centers?)|colleges?)\b",
     "computer training institutes"),
    (r"\b(?:coaching|tuition)\s+(?:centres?|centers?|classes|institutes?)\b", "coaching centres"),
    (r"\b(?:places?\s+where\s+students\s+study|degree\s+colleges?)\b", "colleges"),
)


def usual_category(text: str) -> str:
    """The usual name of a category: "tech institutes" is "engineering colleges". Anything else is left as typed."""
    cleaned = " ".join(text.split()).casefold()
    for pattern, usual in _USUAL_CATEGORY:
        if re.search(pattern, cleaned):
            return usual
    return cleaned
