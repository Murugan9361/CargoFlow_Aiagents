"""Where an organisation says it is, read from its own website. No list of places is used.

A place counts as confirmed when the site shows it as its address: in the address it declares in schema.org
data, or on a line that also carries a postcode or a street number. A place that is only mentioned in running
text ("we deliver to ...") is kept as unconfirmed. For a search of a whole country the country must be shown the
same way, or by a phone number written with that country's code.
"""

import math
import re
from dataclasses import dataclass

from app import geo
from app.adapters.web.fetch import Site, _page_words
from app.services import contacts

ADDRESS_LINE = 300  # a longer line is a paragraph, not an address
_NUMBER = re.compile(r"(?<![\w.])\d{1,6}(?![\w.]\d)")
_POSTCODE = re.compile(
    r"\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b|\b[A-Z]\d[A-Z] ?\d[A-Z]\d\b|\b\d{4} ?[A-Z]{2}\b|\b\d{5}-\d{3,4}\b|\b\d{3}-\d{4}\b|\b\d{2}-\d{3}\b"
)


def looks_like_address(line: str) -> bool:
    """A line that reads as a postal address or a contact block, not as a sentence that happens to hold a number:
    it carries a postcode, or a street number among comma-separated parts, or a phone number, or says "Address"."""
    if len(line) > ADDRESS_LINE:
        return False
    numbers = [n for n in _NUMBER.findall(line)]
    years = [n for n in numbers if len(n) == 4 and 1900 <= int(n) <= 2099]
    postcodes = [n for n in numbers if 4 <= len(n) <= 6 and n not in years]
    commas = line.count(",") + line.count("،") + line.count("、") + line.count("，")
    if postcodes or _POSTCODE.search(line):
        return True
    if numbers and commas >= 2:
        return True
    if commas >= 1 and years and len(numbers) > len(years):
        return True
    if contacts.phones_in(line, None):
        return True
    flat = geo.fold(line)
    return any(geo.fold(marker.replace("-", " ")) in flat for marker in _page_words().get("address_markers", ()))


@dataclass(frozen=True)
class Located:
    written: str | None = None  # the words on the site that show the place
    source_url: str | None = None
    verified: bool = False
    method: str | None = None  # "structured data", "address line", "phone country code", "coordinates", "mention"
    country: str | None = None
    country_source: str | None = None
    address: str | None = None
    address_source: str | None = None
    coordinates: list[float] | None = None
    distance_km: float | None = None


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", geo.fold(text))


def _has(text: str, name: str) -> bool:
    """Is the place written in the text as a word of its own? A name inside a longer word does not count. Spacing does
    not matter: "Tamilnadu" and "Tamil Nadu" are the same place, however the owner or the website wrote it."""
    wanted = geo.fold(name)
    if not wanted:
        return False
    if re.search(rf"(?<![^\W\d_]){re.escape(wanted)}(?![^\W\d_])", geo.fold(text)) is not None:
        return True
    squashed = _squash(wanted)
    if len(squashed) < 5:  # too short to match across word breaks without matching by accident
        return False
    words = geo.fold(text).split()
    for start in range(len(words)):
        joined = ""
        for end in range(start, min(start + 4, len(words))):
            joined += re.sub(r"[\W_]+", "", words[end])
            if joined == squashed and (end > start or " " in wanted):
                return True
            if len(joined) >= len(squashed):
                break
    return False


def _lines(site: Site):
    for page in site.pages:
        for line in page.text.split("\n"):
            line = " ".join(line.split())
            if 0 < len(line) <= ADDRESS_LINE:
                yield page, line


def _declared(page) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in page.declared:
        out.setdefault(key, value)
    return out


def _declared_address(d: dict[str, str]) -> str | None:
    parts = [d.get(k) for k in ("street", "locality", "region", "postcode")]
    country = d.get("country")
    if country and len(country) == 2 and geo.country_name(country):
        country = geo.country_name(country)
    line = ", ".join(p for p in (*parts, country) if p)
    return line if d.get("street") or d.get("locality") else None


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def country_of(site: Site, hint: str | None = None) -> tuple[str | None, str | None, str | None, str | None]:
    """(country code, the page that shows it, the words that show it, how), from what the site itself says: the
    address it declares, a phone number written with a country code, or a country named on an address line."""
    for page in site.pages:
        value = _declared(page).get("country")
        if value and (code := (value.upper() if len(value) == 2 and geo.country_name(value) else geo.country_code(value))):
            return code, page.url, f"addressCountry: {value}", "structured data"
    for page in site.pages:
        for raw in page.phones:
            if raw.strip().startswith(("+", "00")) and (number := contacts.normalise_phone(raw)) and (code := contacts.phone_country(number)):
                return code, page.url, f"tel:{raw}", "phone country code"
        for number, start, end in contacts.phones_in(page.text, None):  # only numbers written with a country code
            if code := contacts.phone_country(number):
                return code, page.url, contacts._line(page.text, start, end), "phone country code"
    for page, line in _lines(site):
        if looks_like_address(line) and (found := geo.countries_in(line)):
            if hint in found:
                return hint, page.url, line, "address line"
            if len(found) == 1:
                return found[0], page.url, line, "address line"
    return None, None, None, None


def locate(site: Site, place: str | None, *, areas: list[str] | None = None, country: str | None = None,
           region: str | None = None, centre: list[float] | None = None, radius_km: float | None = None) -> Located:
    """What the organisation's own website shows about where it is, checked against the place that was searched."""
    code, code_source, code_words, code_method = country_of(site, country)
    names = [n for n in (place, *(areas or [])) if n]
    place_is_country = bool(place and country and geo.country_code(place) == country)
    if place_is_country:
        names = [n for n in names if n != place]

    address = address_source = None
    coordinates = None
    for page in site.pages:
        d = _declared(page)
        if not address and (line := _declared_address(d)):
            address, address_source = line, page.url
        if coordinates is None and d.get("lat") and d.get("lon"):
            try:
                coordinates = [float(d["lat"]), float(d["lon"])]
            except ValueError:
                coordinates = None

    def result(**found) -> Located:
        return Located(country=code, country_source=code_source, coordinates=coordinates,
                       **({"address": address, "address_source": address_source} | found))

    # "near X" with a known position: the site's own coordinates decide.
    if centre and coordinates and radius_km:
        far = distance_km((centre[0], centre[1]), (coordinates[0], coordinates[1]))
        if far <= radius_km:
            return result(written=address or f"{coordinates[0]}, {coordinates[1]}", source_url=address_source or site.pages[0].url,
                          verified=True, method="coordinates", distance_km=round(far, 1))

    # The place in the address the site declares.
    for page in site.pages:
        d = _declared(page)
        declared = " ".join(d.get(k, "") for k in ("street", "locality", "region", "postcode"))
        if declared.strip() and any(_has(declared, n) for n in names):
            return result(written=_declared_address(d), source_url=page.url, verified=True, method="structured data")

    # The place on an address line: with a postcode or a street number.
    mention = None
    for page, line in _lines(site):
        if not any(_has(line, n) for n in names):
            continue
        if looks_like_address(line):
            return result(written=line, source_url=page.url, verified=True, method="address line",
                          **({} if address else {"address": line, "address_source": page.url}))
        mention = mention or (page, line)

    if place_is_country or (not names and country):
        # A whole country was searched: the site must show that country.
        if code == country:
            return result(written=code_words, source_url=code_source, verified=True, method=code_method)
        name = geo.country_name(country) or place
        for page, line in _lines(site):
            if name and _has(line, name) or (place and _has(line, place)):
                shown = looks_like_address(line)
                return result(written=line, source_url=page.url, verified=shown, method="address line" if shown else "mention")
        return result()

    if mention is not None:
        return result(written=mention[1], source_url=mention[0].url, verified=False, method="mention")
    # A paragraph that names the place still shows the site knows it, but not as its address.
    for page in site.pages:
        if any(_has(page.text, n) for n in names):
            return result(written=next((n for n in names if _has(page.text, n)), None), source_url=page.url, verified=False,
                          method="mention")
    return result()
