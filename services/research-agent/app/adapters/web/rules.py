"""Small fixed rules for reading an organisation's name and what it says about itself off its own pages.
No AI, no API, no cost, and nothing here knows a place or a kind of organisation.
"""
import re
import unicodedata

from app.adapters.web.fetch import Site

_WORD = r"(?:[A-Z0-9(][\w&.'\u2019()-]*|&|and|of)"
# A name that ends in a company's legal form, in the forms most countries use.
_NAME = re.compile(
    rf"(?<![\w&])((?:{_WORD}[ \t]+){{1,8}}"
    r"(?i:private[ \t]+limited|pvt\.?[ \t]*ltd\.?|\(p\)[ \t]*ltd\.?|p\.?[ \t]+ltd\.?|pty\.?[ \t]*ltd\.?|llp|llc|limited|ltd\.?|"
    r"inc\.?|corp\.?|corporation|plc|gmbh|ag|s\.?a\.?s?|s\.?l\.?|s\.?r\.?l\.?|b\.?v\.?|n\.?v\.?|ltda\.?|oy|ab|a/s|kg))(?!\w)"
)
_LEADING = {
    "welcome", "to", "about", "copyright", "at", "by", "m/s", "the", "contact", "home", "us", "why", "choose",
    "with", "from", "and", "of", "&", "c", "all", "rights", "reserved",
}
_LEGAL = {"private", "limited", "pvt", "ltd", "llp", "llc", "p", "inc", "gmbh", "ag", "plc", "corp", "sa", "srl", "bv"}
# Words of a legal form or of a page heading: a web address made only of these identifies nobody.
_PLAIN = frozenset({
    "services", "service", "agency", "international", "global", "company", "co", "group", "solutions", "and", "the",
    "best", "top", "home", "welcome", "official", "website",
})

_WE = re.compile(r"\b(we are|we're|we\u2019re|we provide|we offer|we speciali[sz]e in|our services include)\b", re.I)
_IS = re.compile(r"\b(is an?|is one of|is the)\b", re.I)
# The kind is being said about somebody else, or denied.
_ABOUT_OTHERS = re.compile(r"\b(for|serve|serves|serving|partner|partners|partnered|clients?|customers?|members?|hire|find)\b", re.I)
_NEGATED = re.compile(r"\b(not|never|no longer)\b|n['\u2019]t\b", re.I)


def _words(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split())


def _clean(raw: str) -> str:
    tokens = raw.split()
    # A long word ending in a full stop is the end of the previous sentence, not part of the name.
    for i in range(len(tokens) - 2, -1, -1):
        if tokens[i].endswith(".") and len(tokens[i]) > 5 and _words(tokens[i]) not in _LEGAL:
            tokens = tokens[i + 1:]
            break
    while tokens and (tokens[0].casefold().strip(".,:") in _LEADING or re.fullmatch(r"[\d.,()-]+", tokens[0])):
        tokens.pop(0)
    return " ".join(tokens)


def ascii_forms(token: str) -> set[str]:
    """How a word may appear in a web address: without its accents, and with German umlauts written out."""
    flat = "".join(c for c in unicodedata.normalize("NFKD", token) if not unicodedata.combining(c))
    long = token.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    long = "".join(c for c in unicodedata.normalize("NFKD", long) if not unicodedata.combining(c))
    return {re.sub(r"[^a-z0-9]", "", form) for form in (flat, long)} - {""}


def _belongs_to(name: str, domain: str, places: frozenset[str] | set[str] = frozenset()) -> bool:
    """True if the website's address is recognisably this organisation's, so a client's or member's name is not
    taken. `places` are the names of the place that was searched: they identify nobody."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    tokens = [t for t in _words(name).split() if t not in _LEGAL]
    distinctive = [t for t in tokens if t not in _PLAIN and t not in places and len(t) >= 3]
    for token in distinctive:
        for form in ascii_forms(token):
            if (form in label) if len(form) >= 4 else label.startswith(form):
                return True
    joined = "".join(form for t in tokens for form in sorted(ascii_forms(t))[:1])
    if distinctive == [] and len(tokens) >= 2 and len(joined) >= 8 and label == joined:
        return True
    acronym = "".join(sorted(ascii_forms(t))[0][0] for t in tokens if t not in ("and", "of") and ascii_forms(t))
    return len(acronym) >= 3 and label.startswith(acronym)


def _sentences(site: Site):
    for page in site.pages:
        for sentence in re.split(r"\n|(?<=[.!?])\s+", page.text):
            if sentence.strip():
                yield sentence.strip()
