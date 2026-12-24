"""Settles where a search is: the country and region of the place that was typed, the centre of "near X", and the
one question that is asked when a name belongs to several places.

Without a geocoder (GEOCODER_URL empty) a place is used exactly as it was typed and nothing is asked here.
"""

from typing import Any

from app import geo
from app.adapters.geocode import Geocoder, GeocoderError, Place

CLOSE = 0.15  # how near in importance a second place must be for the name to count as ambiguous
MAX_OPTIONS = 3


def _label(place: Place) -> str:
    parts = [place.name, place.region if place.region != place.name else None, geo.country_name(place.country)]
    return ", ".join(dict.fromkeys(p for p in parts if p))


def _spelled(typed: str | None, place: Place) -> str | None:
    """The place as the lookup spells it, when it is the same name typed with other spacing or case: "Tamilnadu" and
    "Tamil Nadu" are one name. A different name is never replaced."""
    squash = lambda text: "".join(ch for ch in geo.fold(text) if ch.isalnum())  # noqa: E731
    for candidate in (place.name, place.region, place.locality):
        if typed and candidate and squash(typed) == squash(candidate):
            return candidate[:64]
    return None


def _apply(order: dict[str, Any], place: Place, near: bool, radius: float) -> dict[str, Any]:
    out = dict(order)
    if (spelled := _spelled(out.get("city"), place)) and not near:
        out["city"] = spelled
    if place.country:
        out["country"] = place.country
    if place.region and place.region not in (out.get("city"), out.get("area")):
        out["region"] = place.region[:64]
    if near:  # "near X": X is the area; the city or region it lies in is the place
        out["city"] = (place.locality or place.region or geo.country_name(place.country) or place.name)[:64]
    if out.get("area"):
        out["centre"] = [round(place.lat, 5), round(place.lon, 5)]
        out.setdefault("radius_km", radius)
    return out


def _different(a: Place, b: Place) -> bool:
    return (a.country, a.region) != (b.country, b.region)


async def settle(order: dict[str, Any], geocoder: Geocoder | None, *, radius: float = 10.0, ask: bool = True) -> dict[str, Any]:
    """{"order": the order with what the lookup showed} or {"question": ..., "options": [{"label", "order"}]}.
    `ask=False` (the owner has already answered once) never asks again: the best match is used."""
    if geocoder is None or order.get("world") or order.get("websites") or order.get("centre"):
        return {"order": order}
    city, area = order.get("city"), order.get("area")
    if not (city or area):
        return {"order": order}
    if city and not area and order.get("country") and geo.country_code(city) == order["country"]:
        return {"order": order}  # a whole country: nothing to look up
    near = bool(area and not city)
    name = ", ".join(x for x in (area, city) if x)
    try:
        found = await geocoder.lookup(name, order.get("country"), order.get("language"))
    except GeocoderError as exc:
        return {"order": order, "note": f"The place could not be looked up ({exc}), so it is used as you typed it."}
    if not found:
        return {"order": order}
    best = found[0]
    rivals = [p for p in found[1:] if _different(best, p) and best.importance - p.importance < CLOSE]
    seen, options = {(best.country, best.region)}, [best]
    for place in rivals:
        if (place.country, place.region) not in seen and len(options) < MAX_OPTIONS:
            seen.add((place.country, place.region))
            options.append(place)
    if ask and len(options) > 1 and not order.get("country"):
        return {
            "question": f"There is more than one {best.name}. Which one do you mean?",
            "options": [{"label": _label(p), "order": _apply(order, p, near, radius)} for p in options],
        }
    return {"order": _apply(order, best, near, radius)}
