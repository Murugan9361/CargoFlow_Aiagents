"""A search brief: what kind of organisation the owner wants, and how to read one from a chat message.

India only for now. The city checks live in app/cities.py and the phone check in app/services/verify.py;
another country needs its own version of both, selected by `country`.
"""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import cities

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


class SearchBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 32 characters is the width of the business_type column.
    what: str = Field(min_length=3, max_length=32)
    exclude: list[str] = Field(default_factory=list, max_length=10)
    websites: list[str] = Field(default_factory=list, max_length=MAX_WEBSITES)
    limit: int | None = Field(default=None, ge=1)
    # A neighbourhood inside the city, and how far from it (or from the city's centre) to look.
    area: str | None = Field(default=None, max_length=64)
    radius_km: float | None = Field(default=None, ge=0.2, le=25)
    # Only save organisations for which these are known.
    require: list[Literal["website", "email", "phone"]] = Field(default_factory=list)
    country: Literal["IN"] = "IN"

    @field_validator("what")
    @classmethod
    def _specific(cls, value: str) -> str:
        value = " ".join(value.split()).casefold()
        if len(value) < 3 or value in TOO_GENERAL:
            raise ValueError("Say which kind of organisation, such as colleges, hospitals or hotels.")
        return value

    @field_validator("exclude")
    @classmethod
    def _words(cls, values: list[str]) -> list[str]:
        return [v for value in values if (v := " ".join(value.split()).casefold())]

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


_URL = re.compile(r"(?:https?://|www\.)[^\s,;<>\"']+", re.I)
_VERB = r"^\s*(?:please\s+)?(?:find|search(?:\s+for)?|look\s+for|list|check|show)\s+(?:me\s+)?"
_WHERE = (
    r"(?:(?:with)?in\s+(?P<radius>\d+(?:\.\d+)?)\s*(?:km|kms|kilometers?|kilometres?)\s+(?:of|from)"
    r"|(?P<near>in|near|around))\s+(?P<place>[A-Za-z0-9][A-Za-z0-9 .,'-]*?)"
)
_PLACE = rf"(?:\s+{_WHERE})?"
_TAIL = r"(?:\s+(?:excluding|except|without)\s+(?P<exclude>.+?))?[\s.?!:]*$"
_ORDER = re.compile(
    _VERB + r"(?:(?:the\s+)?(?:top|best)\s+)?(?:(?P<limit>\d{1,3})\s+)?(?P<what>[^\d:].*?)" + _PLACE + _TAIL, re.I
)
# "find near Adyar": a place and no kind of organisation, which is asked for.
_PLACE_ONLY = re.compile(_VERB + r"(?:(?:something|anything)\s+)?" + _WHERE + _TAIL, re.I)


def websites_in(text: str) -> list[str]:
    return [u.rstrip(".)") for u in _URL.findall(text)]


def place_of(text: str) -> dict[str, str]:
    """ "Adyar, Chennai" is an area and a city; "Chennai" a city; "T Nagar" an area whose city is unknown."""
    parts = [p.strip(" .") for p in re.split(r",|\s+in\s+", text) if p.strip(" .")]
    if len(parts) > 1 and parts[-1].casefold() == "india":
        parts.pop()
    if not parts:
        return {}
    if len(parts) > 1 and cities.resolve(parts[-1]):
        return {"area": ", ".join(parts[:-1]), "city": parts[-1]}
    if cities.resolve(parts[0]):
        return {"city": parts[0]}
    area = ", ".join(parts)
    # A landmark that names its city: "Bangalore airport", "Chennai Central".
    for word in re.findall(r"[A-Za-z]+", area):
        if cities.resolve(word):
            return {"area": area, "city": word}
    return {"area": area}


_REQUIRE = re.compile(
    r"\s+(?:that\s+have|having|with)\s+(?:a\s+|an\s+|public\s+)?((?:web\s?sites?|e-?mails?|phones?)"
    r"(?:\s+(?:numbers?|address(?:es)?))?(?:\s*(?:and|,)\s*(?:a\s+)?(?:web\s?sites?|e-?mails?|phones?)"
    r"(?:\s+(?:numbers?|address(?:es)?))?)*)(?=[\s.?!]*$|\s+(?:in|near|around|within)\s)",
    re.I,
)


def requirements_in(text: str) -> list[str]:
    """ "with phone numbers and website" -> ["phone", "website"]."""
    match = _REQUIRE.search(text)
    said = match[1].casefold() if match else ""
    return [name for name, word in (("website", "site"), ("email", "mail"), ("phone", "phone")) if word in said]


def _radius(match: re.Match[str]) -> dict[str, float]:
    return {"radius_km": min(25.0, max(0.2, float(match["radius"])))} if match["radius"] else {}


def from_message(text: str) -> dict[str, Any] | None:
    """The arguments for a search, or None if the message is not an order to search."""
    websites = websites_in(text)
    require = requirements_in(text)
    plain = " ".join(_REQUIRE.sub("", _URL.sub(" ", text)).split())
    match = _PLACE_ONLY.match(plain)
    if match and (match["place"]):
        return {**place_of(match["place"]), **_radius(match)}
    match = _ORDER.match(plain)
    if not match:
        return None
    what = re.sub(
        r"(?i)\b(?:on|from|at)?\s*(?:these|this|the following)?\s*(?:web\s?sites?|links?)$", "", match["what"]
    )
    what = " ".join(what.split()).strip(" ,.:")
    if len(what) < 3:
        return None
    order: dict[str, Any] = {"what": what.casefold()}
    if require:
        order["require"] = require
    if match["place"]:
        place = place_of(match["place"])
        # "in Ooty" names a town, listed or not; "near Ooty" is a locality whose city is asked for.
        if match["near"] == "in" and set(place) == {"area"} and "," not in place["area"]:
            place = {"city": place["area"]}
        order |= place
    order |= _radius(match)
    if match["limit"] and int(match["limit"]) > 0:
        order["limit"] = int(match["limit"])
    if match["exclude"]:
        order["exclude"] = [w.strip() for w in re.split(r",|\band\b", match["exclude"]) if w.strip()]
    if websites:
        order["websites"] = websites
    return order


def complete(order: dict[str, Any]) -> bool:
    return bool(order.get("what") and (order.get("city") or order.get("websites")))


def from_conversation(said: list[str]) -> dict[str, Any] | None:
    """The order in the owner's last message, or an earlier unfinished order completed by it.
    "find hotels" then "T Nagar" then "Chennai" is one search."""
    pending: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    for text in said:
        order = from_message(text)
        if order is None and pending is not None:
            answer = " ".join(text.split()).strip(" .?!")
            place = place_of(re.sub(r"(?i)^(?:it'?s\s+)?(?:in|near|around)\s+", "", answer))
            if not pending.get("city") and (place.get("city") or (not pending.get("area") and len(answer) <= 40)):
                order = {**pending, **place}
            elif not pending.get("what") and 3 <= len(answer) <= 32 and len(answer.split()) <= 3:
                order = {**pending, "what": answer.casefold()}
        elif order is not None and pending is not None and not order.get("what"):
            order = {**pending, **order}
        pending = order if order is not None and not complete(order) else None
    return order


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
