"""Outbound email. Every failure is classified by the one question that matters for a retry:
could the message already have been accepted by the server?"""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    sender: str
    key: str
    reply_to: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Delivery:
    provider: str
    message_id: str
    response: str = ""


class NotSent(Exception):
    """The server definitely did not accept the message. A person may retry it."""


class Rejected(Exception):
    """The message itself is bad (e.g. the recipient does not exist). Retrying will not help."""


class Uncertain(Exception):
    """The message may or may not have gone out. Nothing may resend it without a person checking."""


class EmailProvider(Protocol):
    name: str

    def send(self, email: OutgoingEmail) -> Delivery: ...
