"""Instagram captions and details, made from an approved ad's own words. Nothing is invented.

The caption is the headline, the tagline (only if the ad has one), the body and the call to action, in one language.
The hashtags come from the product and the domain. The link is the ad's own call-to-action link, if it has one.
The alt text is a short description of the poster. The location is not made here: it comes from the Page.
"""
import re
import unicodedata
from typing import Any

from app.social.instagram_publish import MAX_CAPTION

MIN_TAGS = 3
MAX_TAGS = 5
MAX_TAG = 50
ALT_TEXT_LIMIT = 100  # the length Instagram's own alt text field takes
_SKIP = {"and", "the", "for", "with", "from", "of", "in", "on", "to"}
_URL = re.compile(r"https://[^\s<>\"']+")


def _words(text: str) -> list[str]:
    """The letters, marks and digits of a text, split wherever anything else comes. Works for any script."""
    words, word = [], ""
    for char in text:
        if unicodedata.category(char)[0] in "LMN":
            word += char
        elif word:
            words.append(word)
            word = ""
    return [*words, word] if word else words


def _tag(words: list[str]) -> str | None:
    tag = "#" + "".join(w[:1].upper() + w[1:] for w in words)
    return tag if words and len(tag) <= MAX_TAG else None


def hashtags(domain: str, product: str) -> list[str]:
    """3 to 5 hashtags, only from the product and the domain: each as a whole, then their single words.

    Only when that gives fewer than 3, the singular of a plural and then the product and domain together fill the gap.
    A product and domain with too few words can still end up with fewer than 3: nothing else is made up.
    """
    parts, tags = [_words(product), _words(domain.replace("_", " "))], []

    def add(words: list[str]) -> None:
        tag = _tag(words)
        if tag and tag.casefold() not in {t.casefold() for t in tags}:
            tags.append(tag)

    for words in parts:
        add(words)
    singles = [w for words in parts for w in words if len(w) >= 3 and w.casefold() not in _SKIP]
    for word in singles:
        add([word])
    if len(tags) < MIN_TAGS:
        for word in singles:
            if len(tags) < MIN_TAGS and word.endswith("s") and not word.endswith("ss") and len(word) >= 5:
                add([word[:-1]])
    if len(tags) < MIN_TAGS and [w.casefold() for w in parts[0]] != [w.casefold() for w in parts[1]]:
        add([*parts[0], *parts[1]])
    return tags[:MAX_TAGS]


def _https(value: Any) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"https://[^\s<>\"']{1,490}", value) else None


def link(content: dict[str, Any], language: str) -> str | None:
    """The call-to-action link the approved ad carries, in a field of its own or written in its button text. None if it has none."""
    copy = content["best"][language]
    for source in (copy, content, content.get("brief")):
        for key in ("cta_link", "link"):
            if found := _https(source.get(key) if isinstance(source, dict) else None):
                return found
    written = _URL.search(copy.get("cta") or "")
    return _https(written.group(0).rstrip(".,;:!?)")) if written else None


def alt_text(product: str, headline: str) -> str:
    """A short description of the poster, from the product and the headline printed on it."""
    text = f"Poster for {product.strip()}: {headline.strip()}".strip(" :")
    return text if len(text) <= ALT_TEXT_LIMIT else text[:ALT_TEXT_LIMIT - 1].rstrip() + "…"


def make(content: dict[str, Any], domain: str, product: str, language: str | None = None) -> dict[str, Any]:
    """Everything an Instagram post is made of, for one language of an approved ad (the first one by default).

    `caption` is the wording the admin may edit. `suffix` is what is added after it: the link and the hashtags.
    The post is the caption, then the suffix. Instagram allows MAX_CAPTION characters for the two together.
    """
    language = language or content["languages"][0]
    copy = content["best"][language]
    tagline = copy.get("tagline") or copy.get("subline")
    caption = "\n\n".join(p.strip() for p in (copy.get("headline"), tagline, copy.get("primary_text"), copy.get("cta"))
                          if isinstance(p, str) and p.strip())
    tags, url = hashtags(domain, product), link(content, language)
    extra = [*([url] if url and url not in caption else []), *([" ".join(tags)] if tags else [])]
    return {"language": language, "caption": caption, "hashtags": tags, "link": url,
            "alt_text": alt_text(product, copy.get("headline") or ""), "suffix": "".join(f"\n\n{x}" for x in extra),
            "limit": MAX_CAPTION}


def final(details: dict[str, Any], caption: str | None = None) -> str:
    """The text Instagram gets: the caption (the admin's own wording if given), then the link and the hashtags."""
    return (details["caption"] if caption is None else caption).strip() + details["suffix"]
