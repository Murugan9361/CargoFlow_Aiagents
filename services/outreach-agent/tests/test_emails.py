"""Drafting, preview and approval, sending off, SMTP configuration, duplicate prevention and verified events."""

import smtplib
from dataclasses import replace
from typing import Any

import pytest
from app import models as m
from app.adapters import NotSent, OutgoingEmail
from app.adapters.mailer import OFF_MESSAGE, SendingOff, make_mailer, make_smtp
from app.adapters.smtp import SmtpProvider
from app.config import Settings
from app.services import drafting, emails, sending
from app.services.common import Conflict, NotEligible
from cargoflow_shared.db import utcnow
from cargoflow_shared.llm.providers import Completion, Usage
from conftest import SETTINGS, RecordingMailer, add_prospect, drafted, real, sent
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

# ---- 5. AI email generation ------------------------------------------------------------------------


def test_template_email_uses_only_stored_facts(session: Session) -> None:
    prospect = add_prospect(session)
    email = drafting.template_email(drafting.context_for(prospect, "initial", 1))
    assert email.body.startswith("Hello Asha,")
    assert "Lotus Test Logistics" in email.subject and "Lotus Test Logistics in Pune" in email.body
    assert "short call" in email.body and email.body.rstrip().endswith("Team CargoFlow")
    assert drafting.check_text(email.subject, email.body) == []


def test_template_leaves_out_what_is_unknown(session: Session) -> None:
    prospect = add_prospect(session, contact_name=None, location=None, sector=None, research_summary=None)
    body = drafting.template_email(drafting.context_for(prospect, "initial", 1)).body
    assert body.startswith("Hello,") and " in None" not in body and "None" not in body


def test_model_context_has_no_email_or_phone(session: Session) -> None:
    context = drafting.context_for(add_prospect(session), "initial", 1)
    assert "asha@lotustest.example" not in str(context) and "11111" not in str(context)


class FakeProvider:
    name, model, is_mock = "anthropic", "test", False

    def __init__(self, *replies: dict[str, str]) -> None:
        self.replies = list(replies)
        self.calls = 0

    async def complete(self, **_: Any) -> Completion:
        self.calls += 1
        return Completion(drafting.DraftEmail(**self.replies.pop(0)), Usage())


async def test_model_draft_is_checked_and_retried(session: Session) -> None:
    priced = {"subject": "Hi", "body": "Our price is Rs 500 per shipment"}
    clean = {"subject": "Freight at Lotus", "body": "Hello Asha,\n\nA short note.\n\nTeam CargoFlow"}
    provider = FakeProvider(priced, clean)

    async def factory() -> FakeProvider:
        return provider

    written = await drafting.Writer(factory).write(add_prospect(session))
    assert provider.calls == 2 and written.by == "anthropic" and written.email.subject == "Freight at Lotus"


async def test_model_failing_twice_falls_back_to_template(session: Session) -> None:
    bad = {"subject": "Hi [Name]", "body": "Dear {{company}}"}
    provider = FakeProvider(bad, bad)

    async def factory() -> FakeProvider:
        return provider

    written = await drafting.Writer(factory).write(add_prospect(session))
    assert written.by == "template:model_failed"


# ---- 6. preview, edit, approve ----------------------------------------------------------------------


def test_edit_keeps_the_generated_text_and_needs_new_approval(session: Session) -> None:
    email = drafted(session)
    emails.approve(session, email.id, "tester", SETTINGS)
    emails.edit(session, email.id, "New subject", None, "tester")
    session.commit()
    assert email.status == "pending_approval" and email.approved_at is None
    assert email.subject == "New subject" and email.generated_subject != "New subject" and email.edited


def test_edit_refuses_prices_and_placeholders(session: Session) -> None:
    email = drafted(session)
    with pytest.raises(drafting.InvalidDraft):
        emails.edit(session, email.id, None, "Only ₹999 per month", "tester")
    with pytest.raises(drafting.InvalidDraft):
        emails.edit(session, email.id, "Hello [First Name]", None, "tester")


def test_batch_approval_checks_each_email(session: Session) -> None:
    ok = drafted(session)
    other = drafted(session, prospect_id="T-2", email="b@b.example", company_name="B Co")
    emails.reject(session, other.id, "tester", None)
    session.commit()
    result = emails.approve_many(session, [ok.id, other.id, 999], "tester", SETTINGS)
    assert result["approved"] == [ok.id]
    assert {r["email_id"] for r in result["refused"]} == {other.id, 999}


# ---- 7. sending off and real-sending locks ------------------------------------------------------------


def test_defaults_never_send() -> None:
    s = Settings.from_env({})
    assert not s.real_sending_enabled and not s.sends_for_real
    assert s.sending_mode == "off" and isinstance(make_mailer(s), SendingOff)
    assert s.smtp_from_email == "akashh.s@iattechnologies.com"
    assert not s.followup_enabled and not s.reengagement_enabled and s.reengagement_interval_days == 30


def test_each_lock_alone_keeps_sending_off() -> None:
    full = {"EMAIL_REAL_SENDING_ENABLED": "true", "SMTP_HOST": "smtp.test",
            "SMTP_USERNAME": "u", "SMTP_PASSWORD": "p-not-real-1"}  # fmt: skip
    assert Settings.from_env(full).sends_for_real
    for key, value in (("EMAIL_REAL_SENDING_ENABLED", "false"), ("SMTP_HOST", ""), ("SMTP_PASSWORD", "")):
        assert not Settings.from_env(full | {key: value}).sends_for_real, key


def test_there_is_no_simulated_sending() -> None:
    """Nothing is ever recorded as sent unless a real provider accepted it: with sending off, nothing changes."""
    with pytest.raises(NotSent) as error:
        SendingOff().send(OutgoingEmail(key="k", to="a@b.co.in", sender="s", subject="s", text="t"))
    assert str(error.value) == OFF_MESSAGE and OFF_MESSAGE.startswith("Not connected")
    assert not hasattr(m.EmailStatus, "SIMULATED")


def test_with_sending_off_an_approved_email_is_not_sent_and_not_marked_sent(engine: Engine, session: Session) -> None:
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "tester", SETTINGS)
    session.commit()
    mailer = RecordingMailer()
    assert sending.send_one(engine, SETTINGS, mailer, email.id) == 0
    assert sending.send_due(engine, SETTINGS, mailer) == 0
    assert mailer.sent == []
    session.expire_all()
    stored = session.get_one(m.Email, email.id)
    assert stored.status == "approved" and stored.sent_at is None and stored.smtp_message_id is None
    assert stored.events == []


def test_the_queue_says_why_nothing_is_sent_when_sending_is_off(session: Session) -> None:
    ok, why = sending.queue_state(session, SETTINGS, utcnow())
    assert not ok and why == "sending is off: no email provider is connected"


def test_a_sent_email_is_recorded_only_after_the_provider_accepts_it(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, email="asha@lotustest.co.in")
    email = prospect.emails[0]
    assert email.status == "smtp_accepted" and email.mode == "smtp" and email.sent_at is not None
    assert email.smtp_message_id and [e.type for e in email.events] == ["smtp_accepted"]
    assert prospect.response_status == "awaiting_reply"


def test_a_provider_that_refuses_leaves_the_email_failed_and_unsent(engine: Engine, session: Session) -> None:
    class Refusing:
        name = "smtp"

        def send(self, email: OutgoingEmail) -> Any:
            raise NotSent("550 refused")

    settings = real()
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "tester", settings)
    session.commit()
    assert sending.send_one(engine, settings, Refusing(), email.id) == 0
    session.expire_all()
    stored = session.get_one(m.Email, email.id)
    assert stored.status == "failed" and stored.sent_at is None and stored.smtp_message_id is None


def test_only_smtp_is_supported() -> None:
    with pytest.raises(ValueError):
        Settings(email_provider="resend")


# ---- 8. SMTP configuration check, no message sent -----------------------------------------------------


class FakeSmtpServer:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def starttls(self, context: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append("login")

    def noop(self) -> tuple[int, bytes]:
        self.calls.append("noop")
        return 250, b"OK"

    def send_message(self, message: Any) -> dict:
        self.calls.append("send_message")
        return {}

    def quit(self) -> None:
        self.calls.append("quit")


def test_smtp_check_connects_and_logs_in_without_sending() -> None:
    server = FakeSmtpServer()
    provider = SmtpProvider("smtp.test", 587, "user", "pw-not-real-123", "starttls", factory=lambda: server)
    assert "250" in provider.check()
    assert server.calls == ["starttls", "login", "noop", "quit"] and "send_message" not in server.calls


def test_smtp_check_reports_missing_configuration_without_values() -> None:
    with pytest.raises(ValueError) as error:
        make_smtp(Settings(smtp_username="someone"))
    assert "SMTP_HOST is not set" in str(error.value) and "someone" not in str(error.value)


def test_smtp_login_failure_hides_server_text() -> None:
    def factory() -> Any:
        server = FakeSmtpServer()
        server.login = lambda u, p: (_ for _ in ()).throw(
            smtplib.SMTPAuthenticationError(535, b"bad user secret-user")
        )
        return server

    with pytest.raises(NotSent) as error:
        SmtpProvider("smtp.test", 587, "secret-user", "pw-not-real-123", factory=factory).check()
    assert "secret-user" not in str(error.value)


def test_plain_text_login_is_refused() -> None:
    assert any(
        "unencrypted" in p
        for p in Settings(
            smtp_host="h", smtp_username="u", smtp_password="p", smtp_secure="none"
        ).smtp_problems
    )


def test_real_send_goes_through_smtp_mailer_with_footer(engine: Engine, session: Session) -> None:
    settings = real()
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "tester", settings)
    session.commit()
    mailer = RecordingMailer()
    assert sending.send_one(engine, settings, mailer, email.id) == 1
    session.expire_all()
    stored = session.get_one(m.Email, email.id)
    assert stored.status == "smtp_accepted" and stored.mode == "smtp" and stored.smtp_message_id
    out: OutgoingEmail = mailer.sent[0]
    assert "akashh.s@iattechnologies.com" in out.sender and "unsubscribe" in out.text
    assert out.headers["List-Unsubscribe"].startswith("<mailto:")


def test_reserved_addresses_are_never_sent_for_real(engine: Engine, session: Session) -> None:
    email = drafted(session)  # .example address
    with pytest.raises(Conflict):
        emails.approve(session, email.id, "tester", real())


# ---- 9. duplicate send prevention ---------------------------------------------------------------------


def test_an_email_is_sent_once_even_if_asked_twice(engine: Engine, session: Session) -> None:
    settings = real()
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "tester", settings)
    session.commit()
    mailer = RecordingMailer()
    first = sending.send_one(engine, settings, mailer, email.id)
    second = sending.send_one(engine, settings, mailer, email.id)
    assert (first, second) == (1, 0)
    assert sending.send_due(engine, settings, mailer) == 0


def test_only_one_initial_email_per_prospect(session: Session) -> None:
    email = drafted(session)
    prospect = email.prospect
    with pytest.raises(Conflict):
        emails.add_draft(
            session, prospect, drafting.Written(drafting.DraftEmail(subject="x", body="y"), "template")
        )


def test_unapproved_emails_are_never_sent(engine: Engine, session: Session) -> None:
    drafted(session)
    assert sending.send_due(engine, SETTINGS, RecordingMailer()) == 0


def test_interrupted_send_becomes_uncertain_and_is_not_resent(engine: Engine, session: Session) -> None:
    email = drafted(session)
    email.status = "sending"
    session.commit()
    assert sending.recover_interrupted(engine) == 1
    session.expire_all()
    assert session.get_one(m.Email, email.id).status == "uncertain"
    assert sending.send_due(engine, SETTINGS, RecordingMailer()) == 0


def test_daily_limit(engine: Engine, session: Session) -> None:
    ids = []
    for i in range(3):
        e = drafted(session, prospect_id=f"L{i}", email=f"x{i}@x{i}.co.in", company_name=f"Co {i}")
        emails.approve(session, e.id, "tester", real())
        ids.append(e.id)
    session.commit()
    assert sending.send_due(engine, replace(real(), daily_limit=2), RecordingMailer()) == 2


# ---- 10. verified email events ------------------------------------------------------------------------


def _accepted(engine: Engine, session: Session) -> m.Email:
    settings = real()
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "tester", settings)
    session.commit()
    sending.send_one(engine, settings, RecordingMailer(), email.id)
    session.expire_all()
    return session.get_one(m.Email, email.id)


def test_delivery_is_only_recorded_from_a_verified_source(engine: Engine, session: Session) -> None:
    email = _accepted(engine, session)
    with pytest.raises(Conflict):
        emails.record_event(session, email.id, "opened", "dsn", "pixel", "tester")
    with pytest.raises(Conflict):
        emails.record_event(session, email.id, "delivery_confirmed", "guess", "trust me", "tester")
    emails.record_event(session, email.id, "delivery_confirmed", "dsn", "Status: 2.0.0 delivered", "tester")
    session.commit()
    assert email.status == "delivery_confirmed" and email.events[-1].source == "dsn"


def test_an_email_that_never_went_out_can_never_be_delivered_or_bounced(engine: Engine, session: Session) -> None:
    email = drafted(session)
    emails.approve(session, email.id, "tester", SETTINGS)
    session.commit()
    sending.send_one(engine, SETTINGS, RecordingMailer(), email.id)  # sending is off: nothing happens
    session.expire_all()
    with pytest.raises(Conflict):
        emails.record_event(session, email.id, "delivery_confirmed", "dsn", "Status: 2.0.0", "tester")


def test_bounce_blocks_further_email(engine: Engine, session: Session) -> None:
    email = _accepted(engine, session)
    emails.record_event(session, email.id, "bounced", "dsn", "Status: 5.1.1 user unknown", "tester")
    session.commit()
    prospect = email.prospect
    with pytest.raises(NotEligible):
        emails.add_draft(session, prospect, drafting.Written(drafting.DraftEmail(subject="s", body="b"), "t"),
                         kind="reengagement")  # fmt: skip
    assert (
        session.scalar(select(func.count()).select_from(m.EmailEvent).where(m.EmailEvent.type == "bounced"))
        == 1
    )
