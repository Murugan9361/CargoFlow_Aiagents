"""Picks the mailer: simulation unless every real-sending lock is open, then SMTP (the only provider)."""

import logging

from app.adapters import Delivery, EmailProvider, OutgoingEmail
from app.adapters.smtp import SmtpProvider
from app.config import Settings

log = logging.getLogger(__name__)


class SimulatedMailer:
    """Records that a send would have happened. Opens no connection and sends nothing."""

    name = "simulation"

    def send(self, email: OutgoingEmail) -> Delivery:
        log.info("simulated email, nothing sent", extra={"send_key": email.key})
        return Delivery(self.name, f"simulated-{email.key}", "simulated: not sent")


def make_mailer(settings: Settings) -> EmailProvider:
    if not settings.sends_for_real:
        return SimulatedMailer()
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
