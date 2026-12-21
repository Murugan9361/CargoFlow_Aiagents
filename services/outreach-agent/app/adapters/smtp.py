"""SMTP, the only outbound email provider of the Outreach Agent (Python's standard smtplib)."""

import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Any

from app.adapters import Delivery, NotSent, OutgoingEmail, Rejected, Uncertain


class SmtpProvider:
    name = "smtp"

    def __init__(
        self,
        host: str,
        port: int,
        username: str = "",
        password: str = "",
        security: str = "starttls",
        factory: Callable[[], Any] | None = None,
        timeout: float = 15,
    ) -> None:
        self._username = username
        self._password = password
        self._security = security
        context = ssl.create_default_context()
        if factory is not None:
            self._factory = factory
        elif security == "ssl":
            self._factory = lambda: smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            self._factory = lambda: smtplib.SMTP(host, port, timeout=timeout)
        self._context = context

    def _open(self) -> Any:
        try:
            server = self._factory()
        except (OSError, smtplib.SMTPException) as exc:
            raise NotSent(f"SMTP: could not connect ({type(exc).__name__})") from exc
        try:
            if self._security == "starttls":
                server.starttls(context=self._context)
            if self._username:
                server.login(self._username, self._password)
        except (OSError, smtplib.SMTPException) as exc:
            self._close(server)
            # Only the exception type: server text can echo the username.
            raise NotSent(f"SMTP: TLS or login failed ({type(exc).__name__})") from exc
        return server

    @staticmethod
    def _close(server: Any) -> None:
        try:
            server.quit()
        except (OSError, smtplib.SMTPException):
            pass

    def check(self) -> str:
        """Connects, negotiates TLS, logs in and says NOOP. Sends no message."""
        server = self._open()
        try:
            code, _ = server.noop()
        except (OSError, smtplib.SMTPException) as exc:
            raise NotSent(f"SMTP: server did not answer NOOP ({type(exc).__name__})") from exc
        finally:
            self._close(server)
        return f"SMTP server answered {code} after connect{', TLS' if self._security != 'none' else ''}" + (
            " and login" if self._username else ""
        )

    def send(self, email: OutgoingEmail) -> Delivery:
        message = EmailMessage()
        message["From"] = email.sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message["Date"] = formatdate()
        message["Message-ID"] = make_msgid(domain=parseaddr(email.sender)[1].partition("@")[2] or None)
        if email.reply_to:
            message["Reply-To"] = email.reply_to
        for name, value in email.headers.items():
            message[name] = value
        message.set_content(email.text)

        server = self._open()
        try:
            try:
                refused = server.send_message(message)
            except smtplib.SMTPRecipientsRefused as exc:
                codes = [code for code, _ in exc.recipients.values()]
                if codes and all(code >= 500 for code in codes):
                    raise Rejected(f"SMTP: recipient refused {codes}") from exc
                raise NotSent(f"SMTP: recipient temporarily refused {codes}") from exc
            except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPNotSupportedError) as exc:
                raise NotSent(f"SMTP: server refused the message ({type(exc).__name__})") from exc
            except (OSError, smtplib.SMTPException) as exc:
                raise Uncertain(f"SMTP: connection failed while sending ({type(exc).__name__})") from exc
        finally:
            self._close(server)
        if refused:
            raise Rejected(f"SMTP: recipient refused {sorted(refused)}")
        return Delivery(self.name, str(message["Message-ID"]), "250 accepted for delivery")
