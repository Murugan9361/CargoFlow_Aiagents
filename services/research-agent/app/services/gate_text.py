"""The words the page and the chat use to say exactly what an approval did. Written from counts, never by a model."""

from typing import Any


def _leads(n: int) -> str:
    return f"{n} lead" if n == 1 else f"{n} leads"


def _skipped(skipped: list[dict[str, Any]]) -> str:
    parts = []
    for r in skipped:
        why = r["why"].removeprefix("Cannot be approved: ").rstrip(".")
        if r.get("handoff") in ("sent", "pending_delivery"):
            parts.append(f"Row {r['number']} was already sent.")
        else:
            parts.append(f"Row {r['number']} was Unverified and was not sent ({why[:1].lower() + why[1:]}).")
    return " ".join(parts)


def sent_message(done: dict[str, Any], online: bool | None = None) -> str:
    sent, skipped = done["sent"], done.get("skipped") or []
    tail = (" " + _skipped(skipped)) if skipped else ""
    if done.get("failed"):
        names = ", ".join(f"row {done['numbers'].get(i, '?')}" for i, _ in done["failed"])
        tail += f" Could not send {names}: {done['failed'][0][1]}"
    if not sent:
        if done.get("already"):
            return f"Nothing new to send: {_leads(done['already'])} already went to the Outreach Agent.{tail}"
        return f"Nothing was sent.{tail}"
    n = len(sent)
    if done.get("where") == "outreach":  # the person only chose them here: they are approved in the Outreach Agent
        head = (f"Sent {n} to the Outreach Agent for approval there. Nothing is emailed until you approve them there "
                "and approve the drafts.")
    elif online is False:
        head = (f"Approved {n}. {offline_note(n)} Nothing is emailed until you approve the drafts.")
    else:
        head = f"Sent {n} to the Outreach Agent. Drafts will appear there. Nothing is emailed until you approve the drafts."
    return f"{head}{tail}"


def rejected_message(done: dict[str, Any]) -> str:
    rejected, kept = done["rejected"], done.get("kept") or []
    out = ""
    if rejected:
        rows = ", ".join(str(r["number"]) for r in rejected)
        out = f"Rejected row{'s' if len(rejected) != 1 else ''} {rows}. {'It was' if len(rejected) == 1 else 'They were'} not sent and will not be."
    if kept:
        out += " " + " ".join(f"Row {r['number']} was already sent and cannot be rejected." for r in kept)
    return out.strip() or "Nothing was rejected."


def offline_note(n: int) -> str:
    return f"Outreach is offline: {n} queued. They will arrive when it is back."


def contact_line(*, checked: int, with_contact: int, verified: int, not_checked: int) -> str:
    """What the checks found, in real numbers: "29 of 148 checked sites have a public email or phone and can be approved.
    119 have none. 287 were not checked." "None of the 148 checked sites has a public email or phone" is said only when
    the count is truly zero."""
    tail = f" {not_checked} {'was' if not_checked == 1 else 'were'} not checked." if not_checked else ""
    if checked <= 0 and not with_contact:
        return "No site was checked." + tail
    if with_contact <= 0:
        return f"None of the {checked} checked sites has a public email or phone, so none can be approved.{tail}"
    sites = "site has" if with_contact == 1 and checked == 1 else "sites have"
    cannot = with_contact - verified
    if cannot <= 0:
        head = f"{with_contact} of {checked} checked {sites} a public email or phone and can be approved."
    else:
        head = (f"{with_contact} of {checked} checked {sites} a public email or phone. "
                f"{verified} can be approved and {cannot} cannot be approved.")
    none = max(checked - with_contact, 0)
    middle = f" {none} {'has' if none == 1 else 'have'} none." if none else ""
    return f"{head}{middle}{tail}"
