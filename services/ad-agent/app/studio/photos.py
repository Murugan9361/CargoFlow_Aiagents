"""AI-made product photographs, using the OpenAI key stored for this agent.

Each picture costs money, so one is made once per product and reused, with a daily limit.
"""
import base64
import hashlib
import logging
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app import config

log = logging.getLogger(__name__)
URL = "https://api.openai.com/v1/images/generations"
PROMPT = (
    "Realistic, premium commercial advertising photograph of {product} (business area: {domain}). "
    "The product is clearly the subject, sharp and appetising or desirable, placed in the upper half of the frame "
    "with a calm, darker lower area. Natural light, shallow depth of field. "
    "No text, no letters, no logos, no brand names, no labels, no watermarks."
)


def folder() -> Path:
    return Path(os.environ.get("STUDIO_PHOTO_DIR", "/srv/photos"))


def name_for(product: str, variant: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", product.lower()).strip("-")[:40]
    digest = hashlib.sha256(product.strip().lower().encode()).hexdigest()[:8]
    return f"{slug or 'product'}-{digest}-{variant}.jpg"


async def make(product: str, domain_name: str, variant: int, kit: Any) -> str | None:
    """The file name of this product's picture, made now if needed. None means use the stock photo."""
    from app.studio import creative  # creative reads this module's folder

    if kit is None or (variant == 0 and creative.has_own_photo(product)):
        return None
    name = name_for(product, variant)
    path = folder() / name
    if path.is_file():
        return name
    try:
        provider = await kit.db(kit.make_provider)
        if provider.is_mock:
            key = config.openai_key()  # no key in Settings: the one in infra/.env
        elif provider.name == "openai":
            key, _ = await kit.db(kit.resolve_key)
        else:
            key = None
        if key is None or await kit.db(kit.cap_reason):
            return None
        limit = int(os.environ.get("STUDIO_PHOTO_DAILY_LIMIT", "30"))
        if sum(date.fromtimestamp(p.stat().st_mtime) == date.today() for p in folder().glob("*.jpg")) >= limit:
            log.warning("daily picture limit reached", extra={"limit": limit})
            return None
        body = {
            "model": config.OPENAI_IMAGE_MODEL,
            "prompt": PROMPT.format(product=product, domain=domain_name),
            "size": "1536x1024",
            "quality": "low",  # as good to look at, and about five times faster
            "output_format": "jpeg",
            "output_compression": 80,
        }
        response = None
        for attempt in (1, 2):  # a dropped connection is common enough to try once more
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(50.0, connect=10.0)) as client:
                    response = await client.post(URL, json=body, headers={"Authorization": f"Bearer {key}"})
                break
            except httpx.TransportError:
                if attempt == 2:
                    raise
        if response.status_code >= 400:
            # The vendor's message explains the refusal (no access, no credit) and holds no key.
            log.error("picture generation refused: HTTP %s %s", response.status_code,
                      str(response.json().get("error", {}).get("code")))
            return None
        folder().mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(response.json()["data"][0]["b64_json"]))
    except Exception:
        log.exception("picture generation failed")
        return None
    return name
