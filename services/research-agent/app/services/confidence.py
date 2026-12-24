"""How much the stored evidence supports a result, from 0 to 100, with the reason for every point.

Worked out from the evidence each time it is shown, by fixed arithmetic. "Own website" means the
organisation published it; a second source (a second public page) agreeing is what counts as
independent support.
"""

from typing import Any
from urllib.parse import urlsplit

from app import brief, geo
from app.services import verify

VERIFIED, PARTIAL, UNVERIFIED, REJECTED = "verified", "partial", "unverified", "rejected"
LEVELS = (VERIFIED, PARTIAL, UNVERIFIED, REJECTED)

# field: (points when on the organisation's own website, points when only listed, what to call it)
WEIGHTS = {
    "company_name": (20, 10, "Name"),
    "business_type": (20, 8, "Kind of organisation"),
    "location": (15, 7, "Place"),
    "address": (10, 5, "Address"),
    "email": (10, 4, "Email"),
    "phone": (10, 4, "Phone"),
}
SECOND_SOURCE = 5  # for each field a second public page also agrees with
MAX_SECOND_SOURCE = 15


def _host(fields: dict) -> str:
    website = (fields.get("website") or {}).get("value") or ""
    host = urlsplit(website if "://" in website else f"//{website}").hostname or ""
    return host.removeprefix("www.")


def _directory(fields: dict) -> bool:
    """Saved before the filter knew the site: a directory's pages are not the organisation's own."""
    host = _host(fields)
    return bool(host) and not verify.is_company_domain(host, any_organisation=True)


def level(evidence: dict[str, Any] | None, review_status: str | None) -> tuple[str, list[str]]:
    """Verified needs the organisation's own website to confirm it. Being found by a search is never enough.

    Only a person rejects: nothing is rejected automatically.
    """
    if review_status == REJECTED:
        return REJECTED, ["A person rejected it"]
    fields = (evidence or {}).get("fields")
    if not fields:
        return UNVERIFIED, ["No evidence was stored for it"]
    if _directory(fields):
        return UNVERIFIED, ["Its website is a directory or listing site, not the organisation's own"]
    if evidence.get("website_not_opened"):
        return UNVERIFIED, ["Its website could not be opened. The source is kept"]

    own = {name for name, field in fields.items() if (field or {}).get("status") == "verified"}
    checks = (
        ("name", "company_name" in own),
        ("kind of organisation", "business_type" in own),
        ("place", "location" in own),
        ("public email or phone", bool(own & {"email", "phone"})),
    )
    confirmed = [label for label, ok in checks if ok] + (["address"] if "address" in own else [])
    missing = [label for label, ok in checks if not ok]
    if not missing:
        result, reasons = VERIFIED, [f"Its own website confirms the {', '.join(confirmed)}"]
    elif confirmed:
        result = PARTIAL
        reasons = [f"Confirmed on its own website: {', '.join(confirmed)}", f"Not confirmed: {', '.join(missing)}"]
    elif any((field or {}).get("also_listed_in") for field in fields.values()):
        result, reasons = PARTIAL, ["Two public sources agree, but nothing is confirmed on its own website"]
    else:
        return UNVERIFIED, ["Only listed by a source. Nothing is confirmed on its own website"]
    if geo.is_public_body(_host(fields)):
        reasons.append("Its web address is a government or education one")
    return result, reasons


def approvable(evidence: dict[str, Any] | None) -> str | None:
    """None if a person may approve this result, else the reason it is Unverified and cannot be approved.

    Verified is decided by code alone, with no model: the organisation's official website (a primary source) was
    opened and its domain, title or page text shows the organisation's name, or its address, or its place; and at
    least one email or phone was read from that site, with the page, the time and the exact words. A value known only
    from a list, a directory or another secondary source never counts. Whether the place that was searched is shown
    on the site is a caution for the person reading the row (see `caution`), not a reason to refuse it."""
    if (evidence or {}).get("listed_only"):
        why = (evidence.get("listed_reason") or "its own website could not be confirmed").rstrip(".")
        return f"It is named by a published list only ({why}). Nothing is confirmed on its own website."
    fields = (evidence or {}).get("fields")
    if not fields:
        return "No evidence was stored for it, so it cannot be approved."
    if _directory(fields):
        return "Its website is a directory or listing site, not the organisation's official site."
    if evidence.get("website_not_opened"):
        return "Its official website could not be opened."
    if not any((fields.get(key) or {}).get("status") == "verified" for key in SITE_CONFIRMS):
        return "Its official website does not show the organisation's name, address or place."
    found = [
        f for key in ("email", "phone")
        if (f := fields.get(key) or {}).get("status") == "verified" and f.get("value") and f.get("source_url")
        and f.get("source_type", "primary") == "primary"
    ]
    if not found:
        if any((f := fields.get(key) or {}).get("value") and f.get("source_type") == "secondary" for key in ("email", "phone")):
            return "Its email or phone is known from a secondary source only and is not confirmed on its official website."
        return "No email or phone was found on its official website."
    return None


# What may confirm that a website is the organisation's own: its name, its address or its place, read from its pages.
SITE_CONFIRMS = ("company_name", "address", "location")


def caution(evidence: dict[str, Any] | None) -> str | None:
    """Something to look at before approving a row that may still be approved: the place that was searched is not
    shown on the website. None when there is nothing to say."""
    searched = (evidence or {}).get("searched_city")
    searched = brief.tidy_place(searched)[0] if searched else searched  # a run saved before the filter words were split
    fields = (evidence or {}).get("fields") or {}
    if searched and fields and (fields.get("location") or {}).get("status") != "verified":
        return f"Its website does not show {searched}."
    return None


def score(evidence: dict[str, Any] | None) -> tuple[int | None, list[str]]:
    fields = (evidence or {}).get("fields")
    if not fields:
        return None, []
    total, agreed, reasons = 0, 0, []
    directory = _directory(fields)
    if directory:
        reasons.append("Its website is a directory or listing site, so nothing on it counts as its own")
    for name, (own, listed, label) in WEIGHTS.items():
        field = fields.get(name) or {}
        status = field.get("status")
        if directory and status == "verified":
            status = "unverified"
        if status == "verified":
            total += own
            reasons.append(f"{label}: on its own website (+{own})")
        elif status == "unverified" and field.get("value"):
            total += listed
            reasons.append(f"{label}: listed or mentioned only, not confirmed (+{listed})")
        else:
            reasons.append(f"{label}: not found (+0)")
        agreed += bool(field.get("also_listed_in"))
    if agreed:
        bonus = min(MAX_SECOND_SOURCE, agreed * SECOND_SOURCE)
        total += bonus
        reasons.append(f"A second public listing agrees on {agreed} of these (+{bonus})")
    return min(100, total), reasons
