"""Spec tests AD1, AD2, AD3. AD4, AD5 and AD7 need poster, trade_flows.md and click-to-WhatsApp, which are not built."""

import json
import re

from test_drafts import GROUP, client  # noqa: F401

_PRICE = re.compile(r"(₹|\bRs\.?|\bINR\b|\bUSD\b|\$)\s?\d|\d\s?(%|rupees|lakhs?)|\b(save|savings?|cheapest|discount|offer price)\b", re.I)
_CUSTOMER = re.compile(r"\b(testimonial|our customer|trusted by|says|said)\b|“|\"[^\"]{20,}\"", re.I)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_AD1_copy_is_valid_json_with_headline_subline_three_bullets_cta_language(client) -> None:
    content = client.post("/drafts", json=GROUP).json()["content"]
    for lang in ("english", "tamil"):
        copy = content[lang]
        assert set(copy) >= {"headline", "subline", "bullets", "cta"}, copy
        assert len(copy["bullets"]) == 3 and all(copy[k] for k in ("headline", "subline", "cta"))
    json.dumps(content, ensure_ascii=False)  # it is plain JSON


def test_AD2_no_price_saving_customer_name_or_testimonial_in_any_copy(client) -> None:
    for category in client.get("/categories").json():
        for product in [None, *category["products"]]:
            content = client.post("/drafts", json={"category_id": category["id"], "product": product}).json()["content"]
            text = " ".join(_strings(content))
            assert not _PRICE.search(text), (category["id"], product)
            assert not _CUSTOMER.search(text), (category["id"], product)


def test_AD3_an_ad_cannot_go_live_without_approval_and_rejecting_stops_it(client) -> None:
    draft = client.post("/drafts", json=GROUP).json()
    assert draft["status"] == "draft"  # nothing is published by creating it
    rejected = client.post(f"/drafts/{draft['id']}/reject").json()
    assert rejected["status"] == "rejected"
    assert client.post(f"/drafts/{draft['id']}/approve").status_code == 409  # a rejected ad stays stopped
