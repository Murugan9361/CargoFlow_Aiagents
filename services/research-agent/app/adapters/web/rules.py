"""Reads a company's name and business type off its own website with fixed rules. No AI, no API, no cost.

Deliberately strict: it would rather miss a real company than save a wrong one. Like the OpenRouter
extractor, its answer is only a claim; app/services/verify.py still checks it against the pages,
including the city.
"""
import re
from collections import Counter

from app import cities
from app.adapters.web.extract import Claim
from app.adapters.web.fetch import Site
from app.services.verify import GENERIC_NAME_WORDS, words

_WORD = r"(?:[A-Z0-9(][\w&.'\u2019()-]*|&|and|of)"
_NAME = re.compile(
    rf"(?<![\w&])((?:{_WORD}[ \t]+){{1,8}}"
    r"(?i:private[ \t]+limited|pvt\.?[ \t]*ltd\.?|\(p\)[ \t]*ltd\.?|p\.?[ \t]+ltd\.?|llp|limited|ltd\.?))(?!\w)"
)
_LEADING = {
    "welcome", "to", "about", "copyright", "at", "by", "m/s", "the", "contact", "home", "us", "why", "choose",
    "with", "from", "and", "of", "&", "c", "all", "rights", "reserved",
}
_LEGAL = {"private", "limited", "pvt", "ltd", "llp", "p"}

_NOT_A_CARRIER_NAME = re.compile(
    r"\b(academy|institute|institution|association|federation|chamber|college|university|school|"
    r"technologies|technology|software|softech|infotech|infosystems|media|directory)\b", re.I
)
_NOT_A_CARRIER_SENTENCE = re.compile(
    r"\b(we teach|courses?|training (institute|centre|center|programmes?|programs?)|software|saas|"
    r"platform for|directory|marketplace|we are (an?|the) (association|federation))\b", re.I
)

_TYPES = (
    ("NVOCC", re.compile(r"(?i:\bnvoccs?\b|\bnon[- ]vessel[- ]operating\b)")),
    ("CHA", re.compile(r"(?i:\bcustoms? house (agents?|brokers?)\b|\bcustoms? (brokers?|clearing agents?)\b)|\bCHA\b")),
    ("3PL", re.compile(r"(?i:\b3pl\b|\bthird[- ]party logistics\b)")),
    ("Forwarder", re.compile(r"(?i:\bfreight forward(ers?|ing)\b)")),
)
_WE = re.compile(r"\b(we are|we're|we\u2019re|we provide|we offer|we speciali[sz]e in|our services include)\b", re.I)
_IS = re.compile(r"\b(is an?|is one of)\b", re.I)
# The type is being said about somebody else, or denied.
_ABOUT_OTHERS = re.compile(r"\b(for|serve|serves|serving|partner|partners|partnered|clients?|customers?|members?|hire|find)\b", re.I)
_NEGATED = re.compile(r"\b(not|never|no longer)\b|n['\u2019]t\b", re.I)


def _clean(raw: str) -> str:
    tokens = raw.split()
    # A long word ending in a full stop is the end of the previous sentence, not part of the name.
    for i in range(len(tokens) - 2, -1, -1):
        if tokens[i].endswith(".") and len(tokens[i]) > 5 and words(tokens[i]) not in _LEGAL:
            tokens = tokens[i + 1:]
            break
    while tokens and (tokens[0].casefold().strip(".,:") in _LEADING or re.fullmatch(r"[\d.,()-]+", tokens[0])):
        tokens.pop(0)
    return " ".join(tokens)


def _belongs_to(name: str, domain: str) -> bool:
    """True if the website's address is recognisably this company's, so a client's or member's name is not taken."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    tokens = [t for t in words(name).split() if t not in _LEGAL]
    places = {words(n) for names in cities.load().values() for n in names}
    distinctive = [t for t in tokens if t not in GENERIC_NAME_WORDS and t not in places and len(t) >= 3]
    if any((t in label) if len(t) >= 4 else label.startswith(t) for t in distinctive):
        return True
    joined = "".join(tokens)
    if distinctive == [] and len(tokens) >= 2 and len(joined) >= 8 and label == joined:
        return True
    acronym = "".join(t[0] for t in tokens if t not in ("and", "of"))
    return len(acronym) >= 3 and label.startswith(acronym)


def company_name(site: Site) -> str | None:
    found: Counter[str] = Counter()
    for page in site.pages:
        for match in _NAME.finditer(page.text):
            name = _clean(match[1])
            if len(words(name).split()) >= 2 and _belongs_to(name, site.domain):
                found[name] += 1
    return found.most_common(1)[0][0] if found else None


def _sentences(site: Site):
    for page in site.pages:
        for sentence in re.split(r"\n|(?<=[.!?])\s+", page.text):
            if sentence.strip():
                yield sentence.strip()


def business_type(site: Site, name: str) -> tuple[str, str] | None:
    """(type, the sentence in which the company says so), or None."""
    tokens = words(name).split()
    subject = next((t for t in tokens if t not in GENERIC_NAME_WORDS), tokens[0])
    for sentence in _sentences(site):
        cue = _WE.search(sentence)
        if not cue and subject in words(sentence).split():
            cue = _IS.search(sentence)
        if not cue:
            continue
        rest = sentence[cue.end():]
        matches = sorted((m.start(), kind) for kind, pattern in _TYPES if (m := pattern.search(rest)))
        if not matches:
            continue
        start, kind = matches[0]
        if _NEGATED.search(sentence) or _ABOUT_OTHERS.search(rest[:start]):
            continue
        return kind, sentence[:300]
    return None


def _rejected() -> Claim:
    return Claim(is_logistics_company=False, company_name=None, business_type=None, business_type_quote=None, address=None)


class RulesExtractor:
    async def extract(self, site: Site) -> Claim:
        name = company_name(site)
        if not name or _NOT_A_CARRIER_NAME.search(name):
            return _rejected()
        if any(_WE.search(s) and _NOT_A_CARRIER_SENTENCE.search(s) for s in _sentences(site)):
            return _rejected()
        described = business_type(site, name)
        if not described:
            return _rejected()
        kind, quote = described
        return Claim(is_logistics_company=True, company_name=name, business_type=kind, business_type_quote=quote, address=None)

    async def aclose(self) -> None:
        pass
