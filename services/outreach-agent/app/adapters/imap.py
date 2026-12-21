"""Reads the outreach mailbox over IMAP (Python's standard imaplib). Read-only except for one flag:

a message is marked \\Seen only after the agent has matched it to one of its own emails and stored the result.
Mail that is not about an outreach email is left exactly as it was.
"""

import imaplib
from collections.abc import Callable
from datetime import date
from typing import Any


class MailboxError(Exception):
    """The mailbox could not be read. The message never includes a password."""


class ImapMailbox:
    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        folder: str = "INBOX",
        factory: Callable[[], Any] | None = None,
        timeout: float = 20,
    ) -> None:
        self._username, self._password, self._folder = username, password, folder
        self._factory = factory or (lambda: imaplib.IMAP4_SSL(host, port, timeout=timeout))
        self._conn: Any = None

    def __enter__(self) -> "ImapMailbox":
        try:
            self._conn = self._factory()
            self._conn.login(self._username, self._password)
            status, _ = self._conn.select(self._folder)
        except (OSError, imaplib.IMAP4.error) as exc:
            raise MailboxError(f"IMAP: could not open the mailbox ({type(exc).__name__})") from exc
        if status != "OK":
            raise MailboxError(f"IMAP: folder {self._folder!r} could not be selected")
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            if self._conn is not None:
                self._conn.logout()
        except (OSError, imaplib.IMAP4.error):
            pass

    def unseen(self, since: date | None = None, limit: int = 200) -> list[tuple[bytes, bytes]]:
        """(uid, raw message) for unread mail, oldest first. Fetched with PEEK so nothing is marked read."""
        criteria = ["UNSEEN"] + ([f"SINCE {since:%d-%b-%Y}"] if since else [])
        try:
            status, data = self._conn.uid("search", None, *criteria)
            if status != "OK":
                raise MailboxError("IMAP: search failed")
            uids = (data[0] or b"").split()[-limit:]
            messages = []
            for uid in uids:
                status, parts = self._conn.uid("fetch", uid, "(BODY.PEEK[])")
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple) and len(p) > 1), None)
                if status == "OK" and raw:
                    messages.append((uid, raw))
            return messages
        except (OSError, imaplib.IMAP4.error) as exc:
            raise MailboxError(f"IMAP: reading failed ({type(exc).__name__})") from exc

    def mark_seen(self, uid: bytes) -> None:
        try:
            self._conn.uid("store", uid, "+FLAGS", "(\\Seen)")
        except (OSError, imaplib.IMAP4.error) as exc:
            raise MailboxError(f"IMAP: could not mark a message read ({type(exc).__name__})") from exc
