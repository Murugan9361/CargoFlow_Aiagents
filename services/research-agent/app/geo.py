"""Countries, and what tells a public body's website from anyone else's.

No list of places is written here. Country names in many languages come with the phone-number library
(its region data), so "Germany", "Deutschland" and "Allemagne" are all the same country without this
service keeping a list of its own. Any place that is not a country is simply used as the owner typed it.
"""

import json
import unicodedata
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import Any

from phonenumbers.geodata.locale import LOCALE_DATA

_DATA = Path(__file__).with_name("geo.json")


@lru_cache
def _words() -> dict[str, Any]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def fold(text: str) -> str:
    """Lower case, without accents, one space between words: "São  Paulo" and "sao paulo" are the same."""
    flat = unicodedata.normalize("NFKD", text or "")
    flat = "".join(c for c in flat if not unicodedata.combining(c)).casefold()
    return " ".join(flat.replace("’", "'").split())


@lru_cache
def _names() -> dict[str, str]:
    """{name as people write it, folded: two-letter code}, in every language the library knows."""
    found: dict[str, str] = {}
    for code, names in LOCALE_DATA.items():
        for name in names.values():
            if name and not name.startswith("*"):
                found.setdefault(fold(name), code)
    for name, code in _words()["short_names"].items():
        found[fold(name)] = code
    return found


@lru_cache
def _english() -> dict[str, str]:
    """{code: the name in English}. The library stores English under "en", or points to another language."""
    out: dict[str, str] = {}
    for code, names in LOCALE_DATA.items():
        name = names.get("en") or ""
        while name.startswith("*"):
            name = names.get(name[1:]) or ""
        if name:
            out[code] = name
    return out


def codes() -> list[str]:
    return sorted(_english())


def country_name(code: str | None) -> str | None:
    return _english().get((code or "").upper())


def country_code(text: str | None, *, typos: bool = False) -> str | None:
    """The country a piece of text names, in any language, or None. With `typos`, a misspelt English country name is mended."""
    wanted = fold(text or "").strip(" .,")
    if not wanted:
        return None
    names = _names()
    if wanted in names:
        return names[wanted]
    if wanted.startswith("the ") and wanted[4:] in names:
        return names[wanted[4:]]
    if typos and len(wanted) >= 4 and wanted.isascii():
        # A slip of the keyboard, never a different word: letters left out of a name that starts and ends the same.
        english = {fold(name): code for code, name in _english().items()}
        near = [n for n in english if n.isascii() and len(n) >= len(wanted) and n[:1] == wanted[:1] and n[-1:] == wanted[-1:]]
        close = get_close_matches(wanted, near, n=1, cutoff=0.88)
        if close:
            return english[close[0]]
    return None


def is_everywhere(text: str | None) -> bool:
    """ "in the world", "worldwide", "globally": no place at all."""
    return fold(text or "").strip(" .,") in _words()["everywhere"]


def suffix_country(domain: str | None) -> str | None:
    """The country a web address's ending belongs to (".de" is Germany), or None. Endings that anyone may
    register for any purpose (".io", ".co", ".tv") say nothing about where an organisation is."""
    labels = (domain or "").lower().rstrip(".").split(".")
    last = labels[-1] if len(labels) > 1 else ""
    if len(last) != 2 or last in _words()["open_use_suffixes"]:
        return None
    code = "GB" if last == "uk" else last.upper()
    return code if code in LOCALE_DATA else None


def is_public_body(domain: str | None) -> bool:
    """A web address only a government, a regulator, the armed forces or a recognised school or university can
    hold: ".gov", ".edu", "something.gov.xx", "something.ac.xx", "something.gouv.xx" and the like."""
    labels = (domain or "").lower().rstrip(".").split(".")
    if len(labels) < 2:
        return False
    words = _words()
    if labels[-1] in words["public_body_endings"]:
        return True
    return len(labels[-1]) == 2 and labels[-2] in words["public_body_labels"]


def countries_in(text: str) -> list[str]:
    """The countries a line of text names, in the order written. Used on address lines only."""
    flat = f" {fold(text)} "
    found: list[tuple[int, str]] = []
    for name, code in _names().items():
        if len(name) < 4:
            continue
        at = flat.find(f" {name} ")
        if at < 0:
            at = flat.find(f" {name},")
        if at < 0:
            at = flat.find(f" {name}.")
        if at >= 0:
            found.append((at, code))
    return list(dict.fromkeys(code for _, code in sorted(found)))
