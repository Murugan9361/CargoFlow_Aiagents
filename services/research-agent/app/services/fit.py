"""The status a saved result can have, and what counts as a business email address."""
from enum import StrEnum

# Free mailbox providers. An address here is a person's own email, not an organisation's.
PERSONAL_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com",
    "yahoo.com", "yahoo.in", "yahoo.co.in", "yahoo.co.uk", "ymail.com", "rocketmail.com",
    "hotmail.com", "outlook.com", "outlook.in", "live.com", "live.in", "msn.com",
    "icloud.com", "me.com", "mac.com",
    "rediffmail.com", "rediff.com",
    "protonmail.com", "proton.me", "pm.me",
    "aol.com", "gmx.com", "gmx.de", "gmx.net", "web.de", "mail.com", "mail.ru", "yandex.com", "yandex.ru", "qq.com",
    "163.com", "126.com", "naver.com", "zohomail.com", "zohomail.in",
})


def is_business_email(address: str | None) -> bool:
    local, _, domain = (address or "").strip().rpartition("@")
    domain = domain.casefold().rstrip(".")
    return bool(local) and "." in domain and domain not in PERSONAL_EMAIL_DOMAINS


class Status(StrEnum):
    ENRICHED = "Enriched"
    NO_PHONE = "No phone found"
    NO_DECISION_MAKER = "No decision maker"
    DUPLICATE = "Duplicate"
    OUT_OF_PROFILE = "Out of profile"
