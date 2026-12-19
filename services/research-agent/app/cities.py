"""The Indian cities that can be searched, with the other names companies use for them."""
import json
import re
from functools import lru_cache
from pathlib import Path

# What may stand between a city's name and its PIN code in an Indian address.
_BETWEEN = (
    "tamil nadu", "tamilnadu", "tn", "india", "district", "dist", "city", "pin code", "pincode", "pin",
    "andhra pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana", "jharkhand", "karnataka", "kerala",
    "madhya pradesh", "maharashtra", "odisha", "orissa", "punjab", "rajasthan", "telangana", "uttar pradesh", "up",
    "uttarakhand", "west bengal", "wb", "mp", "ap", "ut", "ncr", "delhi", "puducherry", "pondicherry", "chandigarh",
)


@lru_cache
def load() -> dict[str, tuple[str, ...]]:
    raw = json.loads(Path(__file__).with_name("cities.json").read_text(encoding="utf-8"))
    return {city: (city, *aliases) for city, aliases in raw.items()}


def resolve(name: str | None) -> str | None:
    """The canonical spelling for a city name or alias, or None if it is not supported."""
    wanted = " ".join((name or "").split()).casefold()
    for city, names in load().items():
        if wanted in (n.casefold() for n in names):
            return city
    return None


@lru_cache
def pins() -> dict[str, tuple[str, ...]]:
    raw = json.loads(Path(__file__).with_name("city_pins.json").read_text(encoding="utf-8"))
    return {city: tuple(prefixes) for city, prefixes in raw.items()}


@lru_cache
def _address_patterns(city: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    sep = r"[\s,.:;()|/\u2013\u2014-]*"
    between = "|".join(r"\s*".join(map(re.escape, w.split())) for w in sorted(_BETWEEN, key=len, reverse=True))
    pin = r"(?<!\d)(?:" + "|".join(pins()[city]) + r")\s?\d{3}(?!\d)"
    others = [n for c, names in load().items() if c != city for n in names]
    found = []
    for name in load()[city]:
        # "Navi Mumbai 400703" is not an address in Mumbai.
        longer = [o[: -len(name)] for o in others if o.casefold().endswith(" " + name.casefold())]
        guard = "".join(f"(?<!{re.escape(prefix)})" for prefix in longer)
        written = guard + r"(?<!\w)" + r"\s+".join(map(re.escape, name.split())) + r"(?!\w)"
        after = written + sep + rf"(?:(?:{between})(?!\w){sep}){{0,4}}" + pin
        before = pin + sep + written
        found.append((name, re.compile(f"{after}|{before}", re.IGNORECASE)))
    return tuple(found)


def address_in(text: str, city: str) -> str | None:
    """The name `city` is written under, if `text` contains an address in that city, else None.

    A city's name alone proves nothing ("we ship through Chennai port"). It has to come with one of
    the city's own PIN codes.
    """
    if city not in load():
        return None  # a town without listed PIN codes: its addresses cannot be confirmed
    return next((name for name, pattern in _address_patterns(city) if pattern.search(text)), None)
