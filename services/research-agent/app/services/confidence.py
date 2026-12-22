"""How much the stored evidence supports a result, from 0 to 100, with the reason for every point.

Worked out from the evidence each time it is shown, by fixed arithmetic. "Own website" means the
organisation published it; a second source (the OpenStreetMap listing) agreeing is what counts as
independent support.
"""

from typing import Any
from urllib.parse import urlsplit

from app.services import verify

VERIFIED, PARTIAL, UNVERIFIED, REJECTED = "verified", "partial", "unverified", "rejected"
LEVELS = (VERIFIED, PARTIAL, UNVERIFIED, REJECTED)

# field: (points when on the organisation's own website, points when only listed, what to call it)
WEIGHTS = {
    "company_name": (20, 10, "Name"),
    "business_type": (20, 8, "Kind of organisation"),
    "location": (15, 7, "City"),
    "address": (10, 5, "Address"),
    "email": (10, 4, "Email"),
    "phone": (10, 4, "Phone"),
}
SECOND_SOURCE = 5  # for each field an OpenStreetMap listing also agrees with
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
        ("city", "location" in own),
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
    if _host(fields).endswith(verify.OFFICIAL_SUFFIXES):
        reasons.append("Its web address is a government or education one")
    return result, reasons


def approvable(evidence: dict[str, Any] | None) -> str | None:
    """None if a person may approve this result, else the reason it is Unverified and cannot be approved.

    Verified means the organisation's official website was opened and confirms its name, and at least
    one email or phone was read from that site, with the page it came from. When the search was for a
    city, the site must also show that city: a hospital in another city is not a lead for this search
    (real data showed Hyderabad hospitals coming back for a Chennai search).
    """
    fields = (evidence or {}).get("fields")
    if not fields:
        return "No evidence was stored for it, so it cannot be approved."
    if _directory(fields):
        return "Its website is a directory or listing site, not the organisation's official site."
    if evidence.get("website_not_opened"):
        return "Its official website could not be opened."
    if (fields.get("company_name") or {}).get("status") != "verified":
        return "Its official website does not confirm the organisation's name."
    if evidence.get("searched_city") and (fields.get("location") or {}).get("status") != "verified":
        return f"Its official website does not show {evidence['searched_city']}."
    found = [
        f for key in ("email", "phone")
        if (f := fields.get(key) or {}).get("status") == "verified" and f.get("value") and f.get("source_url")
    ]
    if not found:
        return "No email or phone was found on its official website."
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
