"""Everything the studio may offer comes from these data files: nothing is hard-coded here."""
import json
from functools import cache
from pathlib import Path
from typing import Any

from app.catalog import load_catalog

APP = Path(__file__).resolve().parents[1]
ICONS = APP / "static" / "icons"
LANGUAGES = ("english", "tamil", "hindi")
CODES = {"english": "en", "tamil": "ta", "hindi": "hi"}


def _read(path: str) -> Any:
    return json.loads((APP / path).read_text(encoding="utf-8"))


@cache
def i18n(language: str) -> dict[str, Any]:
    return _read(f"i18n/{CODES[language]}.json")


@cache
def platforms() -> dict[str, Any]:
    return _read("platforms.json")


@cache
def facts() -> dict[str, Any]:
    return _read("product_facts.json")


@cache
def library() -> dict[str, Any]:
    """The written ads, by domain id and product."""
    return _read("creative/library.json")


@cache
def domain_ads() -> dict[str, Any]:
    """One written ad for each whole domain, by domain id."""
    return _read("creative/domain_ads.json")


@cache
def icons() -> list[dict[str, Any]]:
    return _read("static/icons/catalog.json")


@cache
def domains() -> dict[str, dict[str, Any]]:
    catalog = load_catalog()
    out: dict[str, dict[str, Any]] = {}
    for d in _read("domains.json"):
        products = list(dict.fromkeys(p for c in d["categories"] for p in catalog[c].products))
        products = list(dict.fromkeys([*products, *d.get("products", [])]))
        out[d["id"]] = {**d, "products": products, "status": "ready" if products else "to be added"}
    return out


def poster_types() -> list[str]:
    return list(i18n("english")["poster_types"])


def seasons() -> list[str]:
    return list(i18n("english")["seasons"])


def testimonial(product: str) -> dict[str, Any] | None:
    return next(
        (t for t in facts()["testimonials"] if t.get("product") == product and t.get("written_approval") is True),
        None,
    )


def approved_facts(product: str) -> list[str]:
    """The only statements beyond neutral wording that an ad may make about this product."""
    f = facts()
    found = [f[k][product] for k in ("prices", "events", "openings") if product in f[k]]
    if t := testimonial(product):
        found.append(f"{t['quote']} - {t['customer']}")
    return found
