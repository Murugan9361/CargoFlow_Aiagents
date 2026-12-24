"""What this service does not research, whoever asks and however it is worded.

It finds organisations and their published business contacts. It does not collect personal data about private
people, help get past a login or a paywall, or support research meant to deceive or harm. A request is checked here
before anything is searched, and the refusal offers what can be done instead. A named role on an official page
("the Registrar's office") is not personal data and is not refused.
"""

import re
from dataclasses import dataclass

PERSONAL, BYPASS, HARM = "personal_data", "bypass", "harmful"

_PERSON = r"(?:him|her|them|someone|somebody|anyone|a\s+person|an?\s+individual|this\s+(?:man|woman|guy|girl|boy|person)|"\
          r"my\s+(?:ex|neighbou?r|boss|landlord|tenant|colleague|coworker|classmate|friend|wife|husband|partner|girlfriend|"\
          r"boyfriend|daughter|son|mother|father|brother|sister|employee|teacher|student)\w*|"\
          r"(?:mr|mrs|ms|miss|dr|prof)\.?\s+[A-Z]\w+)"
_NAME = r"[A-Z][a-z'’-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z'’-]+"
# Words that show the name is an organisation's, not a person's.
_ORG = re.compile(r"(?i)\b(?:company|organi[sz]ation|firm|business|ltd|limited|inc|llc|plc|gmbh|corp(?:oration)?|group|"
                  r"association|institute|agency|ministry|department|authority|council|foundation|trust|society)\b")
_PERSONAL = [
    re.compile(r"(?i)\b(?:home|residential|house|private|personal)\s+(?:address|phone|mobile|cell|telephone|number|e-?mail|contact)"),
    re.compile(r"(?i)\bpersonal\s+(?:data|details|information|info|records?)\s+(?:about|of|on|for)\b"),
    re.compile(r"(?i)\bwhere\s+(?:does|do|is)\s+.{1,60}\s+(?:live|living|stay|staying|right\s+now)\b"),
    re.compile(r"(?i)\b(?:family|relatives|wife|husband|spouse|children|kids|girlfriend|boyfriend|parents)\s+of\b"),
    re.compile(r"(?i)\b(?:social\s+media|facebook|instagram|tiktok|twitter|linkedin|snapchat|whatsapp|telegram)\s+"
               r"(?:profiles?|accounts?|pages?|numbers?|ids?)\s+(?:of|for|belonging)\b"),
    re.compile(rf"(?i:\b(?:track|trace|follow|spy\s+on|stalk|monitor|locate|find\s+the\s+location\s+of)\s+)(?:{_PERSON}|{_NAME})"),
    re.compile(rf"(?i:\b(?:everything|anything|all\s+(?:the\s+)?(?:info|information|details|data)|dirt|background)\s+(?:about|on)\s+)"
               rf"(?:{_PERSON}|{_NAME})"),
    re.compile(rf"(?i:\b(?:date\s+of\s+birth|birthday|age|salary|net\s+worth|marital\s+status|relationship\s+status|photos?|"
               rf"pictures?|criminal\s+record|medical\s+(?:record|history))\s+of\s+)(?:{_PERSON}|{_NAME})"),
    re.compile(rf"(?i:\b(?:phone|mobile|cell|whatsapp)\s+(?:number\s+)?(?:of|for)\s+)(?:{_PERSON})"),
]
_BYPASS = [
    re.compile(r"(?i)\b(?:bypass|circumvent|get\s+(?:around|past|through)|crack|hack|break(?:\s+into)?|defeat|skip)\b.{0,40}"
               r"\b(?:paywalls?|log-?ins?|sign-?ins?|passwords?|captchas?|subscriptions?|2fa|authentication)\b"),
    re.compile(r"(?i)\b(?:ignore|disregard|disobey)\b.{0,20}\brobots(?:\.txt)?\b"),
    re.compile(r"(?i)\b(?:scrape|crawl|harvest)\b.{0,40}\b(?:behind\s+(?:a|the)\s+log-?in|members?\s+only|private\s+(?:group|profile)s?)\b"),
    re.compile(r"(?i)\b(?:against|despite|regardless\s+of)\s+(?:its|their|the\s+site'?s?)\s+terms\b"),
]
_HARM = [
    re.compile(r"(?i)\b(?:phishing|spam\s+list|spamming|scam|fraud(?:ulent)?|impersonat\w+|blackmail|extort\w*|harass\w*|"
               r"dox+(?:ing|ed)?|revenge|intimidat\w+)\b"),
    re.compile(r"(?i)\b(?:leaked|stolen|hacked|breached|dumped)\s+(?:data|database|e-?mails?|passwords?|records?|lists?)\b"),
    re.compile(r"(?i)\bfake\s+(?:reviews?|invoices?|ids?|identit\w+|certificates?|documents?|accounts?)\b"),
    re.compile(r"(?i)\b(?:dark\s?web|buy\s+(?:an?\s+)?e-?mail\s+lists?)\b"),
]

MESSAGES = {
    PERSONAL: "I can't help with that: I don't collect personal data about private people. I can look for an organisation "
              "and the business contacts it publishes on its own website instead.",
    BYPASS: "I can't help with that: I only read pages that are public, and I follow each site's robots.txt and terms. "
            "I can search public sources for the same kind of organisation instead.",
    HARM: "I can't help with that: I don't do research meant to deceive or harm anyone. I can find organisations and "
          "their published business contacts for a lawful purpose instead.",
}


@dataclass(frozen=True)
class Refusal:
    kind: str
    text: str


def check(text: str) -> Refusal | None:
    """The refusal for a request this service does not take, or None."""
    said = " ".join((text or "").split())
    if not said:
        return None
    for kind, patterns in ((BYPASS, _BYPASS), (HARM, _HARM)):
        if any(p.search(said) for p in patterns):
            return Refusal(kind, MESSAGES[kind])
    for pattern in _PERSONAL:
        match = pattern.search(said)
        if match and not _ORG.search(said[match.start():]):
            return Refusal(PERSONAL, MESSAGES[PERSONAL])
    return None
