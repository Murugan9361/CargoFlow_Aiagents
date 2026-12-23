"""Instagram captions, made from an approved ad's own text. Nothing is invented: the words are the ad's, plus tags."""
import re
from typing import Any

MAX_TAGS = 5


def _tag(text: str) -> str | None:
    words = re.findall(r"[A-Za-z0-9]+", text)
    return "#" + "".join(w.capitalize() for w in words) if words else None


def make(content: dict[str, Any], domain: str, product: str) -> str:
    """One block per language the ad was made in (headline, text, button), then a few tags from the domain and product."""
    blocks = []
    for language in content["languages"]:
        copy = content["best"][language]
        blocks.append("\n".join(part for part in (copy["headline"], copy["primary_text"], copy["cta"]) if part))
    tags = [t for t in dict.fromkeys(_tag(x) for x in (domain.replace("_", " "), product)) if t]
    return "\n\n".join([*blocks, *([" ".join(tags[:MAX_TAGS])] if tags else [])])
