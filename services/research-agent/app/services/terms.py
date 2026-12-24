"""The words a place uses for a kind of organisation ("hospitals" -> "Krankenhaus", "Klinik").

Asked of the agent's own model once, when a run starts. The answer is used to word search queries and to recognise
the kind on a local website; it is never stored as a fact about an organisation. With no model, or an answer that
cannot be read, the search simply runs with the owner's own words.
"""

import json
import logging
from typing import Any

from pydantic import BaseModel

log = logging.getLogger(__name__)
SYSTEM = ("You translate one search term. Give `items`: at most three short strings, the usual words for the given kind "
          "of organisation in the main local language(s) of the given place, in that language's own script. If the "
          "main local language is English, give an empty list. Add nothing else.")


class Words(BaseModel):
    items: list[str] = []


async def local(provider: Any, what: str, place: str) -> list[str]:
    if provider is None or not what or not place:
        return []
    try:
        reply = await provider.complete(
            system=SYSTEM, messages=[{"role": "user", "content": json.dumps({"kind": what, "place": place}, ensure_ascii=False)}],
            schema=Words, max_tokens=120,
        )
        items = list(reply.parsed.items)
    except Exception as exc:  # a model that is down must not stop the search
        log.info("no local words for the search: %s", type(exc).__name__)
        return []
    out = []
    for item in items:
        word = " ".join(str(item).split()).casefold()
        if 2 <= len(word) <= 48 and word != what.casefold() and "http" not in word and "@" not in word:
            out.append(word)
    return list(dict.fromkeys(out))[:3]
