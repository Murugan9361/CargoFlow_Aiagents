"""The written ad library: one ready ad per product, used for plain product posters."""
import base64
from pathlib import Path
from typing import Any

from app.studio import data, photos

PHOTOS = data.APP / "creative" / "photos"
# Catalog products that the library knows under a different name.
_ALIASES = {"mobile phone parts": "electronic parts"}


def lookup(domain: str, product: str) -> dict[str, Any] | None:
    """{language: copy} for this product, or None. English is always present, others only if written."""
    entries = {name.lower(): entry for name, entry in data.library().get(domain, {}).items()}
    name = product.lower()
    if found := entries.get(name) or entries.get(_ALIASES.get(name, "")):
        return found
    if domain in data.domain_ads() and name == data.domains()[domain]["names"]["english"].lower():
        return data.domain_ads()[domain]  # the ad for the whole domain
    # The same product is often listed under several domains: one written ad serves them all.
    return next((e for ads in data.library().values() for p, e in ads.items() if p.lower() == name), None)


def for_brief(b: dict[str, Any]) -> dict[str, Any] | None:
    """The library ad only fits a plain product poster: a season, another tone or length needs new words."""
    if b["poster_type"] != "product" or b["season"] or b["tone"] != "practical" or b["length"] != "normal":
        return None
    return lookup(b["domain_id"], b["product"])


def apply(result: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    return {**result, "best": {**result["best"], **entry, "name": "library"}}


def has_own_photo(product: str) -> bool:
    return (PHOTOS / f"{product.lower().replace(' ', '-')}.jpg").is_file()


def photo(domain: str, product: str, made: str | None = None) -> str | None:
    """A data URL of the picture made for this ad, else the product's own photograph, else its domain's."""
    if made and (path := photos.folder() / Path(made).name).is_file():
        return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()
    # Import and export covers every trade, so show the trade the product itself belongs to.
    trades = [k for k, d in data.domains().items() if product in d["products"]] if domain == "import_export" else []
    own = next((k for k in trades if k != domain), domain)
    names = (product.lower().replace(" ", "-"), f"domain-{own}", f"domain-{domain}")
    path = next((p for n in names if (p := PHOTOS / f"{n}.jpg").is_file()), None)
    if path is None:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()
