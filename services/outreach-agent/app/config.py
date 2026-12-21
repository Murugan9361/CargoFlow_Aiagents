"""Settings come from the environment. Every default is the safe one: simulate, never send for real."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

SERVICE_NAME = "outreach-agent"
DEFAULT_FROM = "akashh.s@iattechnologies.com"
SMTP_SECURE_VALUES = ("starttls", "ssl", "none")


def _bool(value: str, name: str) -> bool:
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"{name} must be true or false, got {value!r}")


@dataclass(frozen=True)
class Settings:
    redis_url: str | None = None
    research_url: str = "http://research-agent:8001"
    handoff_url: str = "http://handoff-agent:8007"

    # Outbound email: SMTP is the only provider.
    email_provider: str = "smtp"
    simulation_mode: bool = True
    real_sending_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from_email: str = DEFAULT_FROM
    smtp_secure: str = "starttls"
    reply_to: str = ""
    daily_limit: int = 30

    # Automation. Both are off until a person turns them on.
    followup_enabled: bool = False
    reengagement_enabled: bool = False
    reengagement_interval_days: int = 30
    reengagement_max_attempts: int = 3
    no_response_days: int = 7

    tick_seconds: int = 60

    # Paced send queue: one approved email at a time, a random gap between sends.
    send_gap_min_seconds: int = 30
    send_gap_max_seconds: int = 120
    # "Send test to myself" goes here (defaults to SMTP_FROM_EMAIL).
    test_recipient: str = ""

    # Mailbox reader for replies, bounces and auto-replies. Off until IMAP_HOST is set.
    imap_host: str = ""
    imap_port: int = 993
    imap_username: str = ""
    imap_password: str = field(default="", repr=False)
    imap_folder: str = "INBOX"
    imap_poll_seconds: int = 120

    # Click tracking: links are added only when a public base URL and a secret are set.
    tracking_base_url: str = ""
    tracking_secret: str = field(default="", repr=False)
    product_url: str = ""
    brochure_url: str = ""

    # Handoff: salespeople assigned in turn, and the business hours of the 15-minute call window (IST).
    salespeople: tuple[str, ...] = ()
    business_start_hour: int = 9
    business_end_hour: int = 18

    def __post_init__(self) -> None:
        if self.email_provider != "smtp":
            raise ValueError(f"EMAIL_PROVIDER must be 'smtp', got {self.email_provider!r}")
        if self.smtp_secure not in SMTP_SECURE_VALUES:
            raise ValueError(
                f"SMTP_SECURE must be one of {', '.join(SMTP_SECURE_VALUES)}, got {self.smtp_secure!r}"
            )
        if self.daily_limit < 0:
            raise ValueError("OUTREACH_DAILY_LIMIT must not be negative")
        if self.reengagement_interval_days not in (15, 30):
            raise ValueError("OUTREACH_REENGAGEMENT_INTERVAL_DAYS must be 15 or 30")
        if not 1 <= self.reengagement_max_attempts <= 3:
            raise ValueError("OUTREACH_REENGAGEMENT_MAX_ATTEMPTS must be between 1 and 3")
        if self.no_response_days < 1:
            raise ValueError("OUTREACH_NO_RESPONSE_DAYS must be at least 1")
        if not 0 <= self.send_gap_min_seconds <= self.send_gap_max_seconds:
            raise ValueError("OUTREACH_SEND_GAP_MIN_SECONDS must be between 0 and OUTREACH_SEND_GAP_MAX_SECONDS")
        if not 0 <= self.business_start_hour < self.business_end_hour <= 24:
            raise ValueError("OUTREACH_BUSINESS_HOURS must look like 09-18")

    @property
    def smtp_problems(self) -> list[str]:
        """What is missing before real SMTP sending could work. Never includes a secret value."""
        problems = []
        if not self.smtp_host:
            problems.append("SMTP_HOST is not set")
        if not self.smtp_port:
            problems.append("SMTP_PORT is not set")
        if not self.smtp_from_email or "@" not in self.smtp_from_email:
            problems.append("SMTP_FROM_EMAIL is not a valid address")
        if self.smtp_username and not self.smtp_password:
            problems.append("SMTP_USERNAME is set but SMTP_PASSWORD is empty")
        if self.smtp_username and self.smtp_secure == "none":
            problems.append("SMTP_SECURE=none would send the password unencrypted; use starttls or ssl")
        return problems

    @property
    def imap_configured(self) -> bool:
        return bool(self.imap_host and self.imap_username and self.imap_password)

    @property
    def tracking_enabled(self) -> bool:
        return bool(self.tracking_base_url and self.tracking_secret and self.product_url)

    @property
    def sends_for_real(self) -> bool:
        """All three locks must be open: simulation off, real sending on, SMTP complete."""
        return not self.simulation_mode and self.real_sending_enabled and not self.smtp_problems

    @property
    def sending_mode(self) -> str:
        return "smtp" if self.sends_for_real else "simulation"

    @property
    def sending_mode_reason(self) -> str:
        if self.sends_for_real:
            return "All three locks are open."
        if self.simulation_mode:
            return "Cause: EMAIL_SIMULATION_MODE is true."
        if not self.real_sending_enabled:
            return "Cause: EMAIL_REAL_SENDING_ENABLED is false."
        return "Cause: SMTP is not fully configured (" + "; ".join(self.smtp_problems) + ")."

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env

        def get(name: str, default: str = "") -> str:
            return e.get(name, "").strip() or default

        return cls(
            redis_url=get("REDIS_URL") or None,
            research_url=get("RESEARCH_AGENT_URL", "http://research-agent:8001").rstrip("/"),
            handoff_url=get("HANDOFF_AGENT_URL", "http://handoff-agent:8007").rstrip("/"),
            email_provider=get("EMAIL_PROVIDER", "smtp").lower(),
            simulation_mode=_bool(get("EMAIL_SIMULATION_MODE", "true"), "EMAIL_SIMULATION_MODE"),
            real_sending_enabled=_bool(
                get("EMAIL_REAL_SENDING_ENABLED", "false"), "EMAIL_REAL_SENDING_ENABLED"
            ),
            smtp_host=get("SMTP_HOST"),
            smtp_port=int(get("SMTP_PORT", "587")),
            smtp_username=get("SMTP_USERNAME"),
            smtp_password=get("SMTP_PASSWORD"),
            smtp_from_email=get("SMTP_FROM_EMAIL", DEFAULT_FROM),
            smtp_secure=get("SMTP_SECURE", "starttls").lower(),
            reply_to=get("OUTREACH_REPLY_TO"),
            daily_limit=int(get("OUTREACH_DAILY_LIMIT", "30")),
            followup_enabled=_bool(get("OUTREACH_FOLLOWUP_ENABLED", "false"), "OUTREACH_FOLLOWUP_ENABLED"),
            reengagement_enabled=_bool(
                get("OUTREACH_REENGAGEMENT_ENABLED", "false"), "OUTREACH_REENGAGEMENT_ENABLED"
            ),
            reengagement_interval_days=int(get("OUTREACH_REENGAGEMENT_INTERVAL_DAYS", "30")),
            reengagement_max_attempts=int(get("OUTREACH_REENGAGEMENT_MAX_ATTEMPTS", "3")),
            no_response_days=int(get("OUTREACH_NO_RESPONSE_DAYS", "7")),
            tick_seconds=int(get("OUTREACH_TICK_SECONDS", "60")),
            send_gap_min_seconds=int(get("OUTREACH_SEND_GAP_MIN_SECONDS", "30")),
            send_gap_max_seconds=int(get("OUTREACH_SEND_GAP_MAX_SECONDS", "120")),
            test_recipient=get("OUTREACH_TEST_RECIPIENT"),
            imap_host=get("IMAP_HOST"),
            imap_port=int(get("IMAP_PORT", "993")),
            imap_username=get("IMAP_USERNAME"),
            imap_password=get("IMAP_PASSWORD"),
            imap_folder=get("IMAP_FOLDER", "INBOX"),
            imap_poll_seconds=int(get("OUTREACH_IMAP_POLL_SECONDS", "120")),
            tracking_base_url=get("OUTREACH_TRACKING_BASE_URL").rstrip("/"),
            tracking_secret=get("OUTREACH_TRACKING_SECRET"),
            product_url=get("OUTREACH_PRODUCT_URL"),
            brochure_url=get("OUTREACH_BROCHURE_URL"),
            salespeople=tuple(x.strip() for x in get("OUTREACH_SALESPEOPLE").split(",") if x.strip()),
            business_start_hour=int(get("OUTREACH_BUSINESS_HOURS", "09-18").partition("-")[0]),
            business_end_hour=int(get("OUTREACH_BUSINESS_HOURS", "09-18").partition("-")[2] or "18"),
        )
