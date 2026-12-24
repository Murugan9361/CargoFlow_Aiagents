"""Picks the mailer: SMTP when sending is switched on and complete, otherwise a mailer that refuses. There is no
simulated sending: an email is recorded as sent only after a real server accepted it."""

import logging

from app.adapters import Delivery, EmailProvider, NotSent, OutgoingEmail
from app.adapters.smtp import SmtpProvider
from app.config import Settings

log = logging.getLogger(__name__)
OFF_MESSAGE = "Not connected: sending is off. No email provider is connected, so nothing can be sent."


class SendingOff:
    """Used while no email provider is connected. It never sends and never pretends to."""

    name = "off"

    def send(self, email: OutgoingEmail) -> Delivery:
        raise NotSent(OFF_MESSAGE)


def make_mailer(settings: Settings) -> EmailProvider:
    if not settings.sends_for_real:
        return SendingOff()
    return SmtpProvider(
        settings.smtp_host,
        settings.smtp_port,
        settings.smtp_username,
        settings.smtp_password,
        settings.smtp_secure,
    )


def make_smtp(settings: Settings) -> SmtpProvider:
    """For the configuration check only. Raises ValueError if the settings are incomplete."""
    if settings.smtp_problems:
        raise ValueError("; ".join(settings.smtp_problems))
    return SmtpProvider(
        settings.smtp_host,
        settings.smtp_port,
        settings.smtp_username,
        settings.smtp_password,
        settings.smtp_secure,
        timeout=8,
    )
