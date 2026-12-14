"""Gmail (or any IMAP server) read directly, with an App Password: one per account.

Where there's no mail app to read (Windows, a headless box, a Linux desktop without
Thunderbird), memoreei signs in itself, read-only. For Gmail that means its own
``[Gmail]/All Mail`` (found by its ``\\All`` flag, so a localised "[Google Mail]" works
too), which holds every message once, sent mail included, with Gmail's thread id and
labels on each (``X-GM-THRID``, ``X-GM-LABELS``). Other servers have no All Mail, so
there it's INBOX, and threads come from the headers.

Each message is known by ``<UIDVALIDITY>/<UID>`` in mail_seen, the way Apple Mail's are
known by their file: new ones are fetched newest first, a batch at a time, and ones that
leave All Mail (deleted, not archived) are marked as the mail app's would be.

The App Password is kept in the database's vault as ``MAIL_PASSWORD_<account id>``.
"""
from __future__ import annotations

import imaplib
import re
import socket
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

from memoreei.connectors.mail.apple_mail import MailUnavailable

GMAIL_HOST = "imap.gmail.com"
PORT = 993
TIMEOUT = 60
FETCH_BATCH = 100
SECRET_PREFIX = "MAIL_PASSWORD_"
APP_PASSWORDS_URL = "https://myaccount.google.com/apppasswords"


def location_for(address: str, host: str = GMAIL_HOST) -> str:
    """The account's place, unique per account: Gmail accounts all share one host."""
    return f"imap://{address.strip().lower()}@{host.strip().lower()}"


def host_of(location: str) -> str:
    return location.rsplit("@", 1)[-1]


def secret_name(account_id: int) -> str:
    return f"{SECRET_PREFIX}{account_id}"


def clean_password(password: str) -> str:
    """Google shows an App Password as four groups of four; spaces are only display."""
    return re.sub(r"\s+", "", password)


@dataclass
class Fetched:
    uid: int
    raw: bytes
    thread: int | None
    labels: list[str]
    received: int | None


class Session:
    """One signed-in, read-only connection. Used from worker threads, one call at a time."""

    def __init__(self, host: str, address: str, password: str) -> None:
        self.host = host
        try:
            self.conn = imaplib.IMAP4_SSL(host, PORT, timeout=TIMEOUT)
        except (OSError, socket.timeout) as exc:
            raise MailUnavailable(f"Can't reach {host} ({exc.__class__.__name__}). Is this computer online?") from None
        try:
            self.conn.login(address, clean_password(password))
        except imaplib.IMAP4.error as exc:
            self.close()
            text = exc.args[0].decode(errors="replace") if exc.args and isinstance(exc.args[0], bytes) else str(exc)
            if host == GMAIL_HOST or "gmail" in host:
                raise MailUnavailable(
                    f"Google didn't accept the App Password for {address}. Make a new one at "
                    f"{APP_PASSWORDS_URL} (it needs 2-Step Verification) and enter it again.") from None
            raise MailUnavailable(f"{host} didn't accept the password for {address}: {text}") from None
        self.gmail = b"X-GM-EXT-1" in b" ".join(
            c if isinstance(c, bytes) else str(c).encode() for c in self.conn.capabilities)

    def close(self) -> None:
        try:
            self.conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def mailbox(self) -> str:
        """All Mail where the server has one (the special-use \\All flag), else INBOX."""
        typ, lines = self.conn.list()
        if typ == "OK":
            for line in lines or []:
                if not isinstance(line, bytes):
                    continue
                m = re.match(rb'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line)
                if m and b"\\All" in m.group("flags").split():
                    name = m.group("name").decode("utf-8", "replace")
                    return name[1:-1].replace('\\"', '"') if name.startswith('"') else name
        return "INBOX"

    def uids(self, mailbox: str) -> tuple[int, list[int]]:
        """(UIDVALIDITY, every UID), opened read-only (EXAMINE): nothing is marked read."""
        quoted = '"' + mailbox.replace("\\", "\\\\").replace('"', '\\"') + '"'
        typ, data = self.conn.select(quoted, readonly=True)
        if typ != "OK":
            raise MailUnavailable(f"Can't open {mailbox} on {self.host}.")
        _, validity = self.conn.response("UIDVALIDITY")
        uidvalidity = int(validity[0]) if validity and validity[0] else 0
        typ, data = self.conn.uid("SEARCH", None, "ALL")
        if typ != "OK":
            raise MailUnavailable(f"{self.host} wouldn't list the mail in {mailbox}.")
        return uidvalidity, [int(u) for u in (data[0] or b"").split()]

    def fetch(self, uids: list[int]) -> list[Fetched]:
        if not uids:
            return []
        items = "(UID INTERNALDATE BODY.PEEK[]" + (" X-GM-THRID X-GM-LABELS)" if self.gmail else ")")
        typ, data = self.conn.uid("FETCH", ",".join(map(str, uids)), items)
        if typ != "OK":
            raise MailUnavailable(f"{self.host} wouldn't send the mail asked for.")
        return parse_fetch(data)


_UID = re.compile(rb"\bUID (\d+)")
_THRID = re.compile(rb"\bX-GM-THRID (\d+)")
_LABELS = re.compile(rb'\bX-GM-LABELS \(((?:[^()"]|"(?:[^"\\]|\\.)*")*)\)')
_DATE = re.compile(rb'\bINTERNALDATE "([^"]+)"')
_LABEL = re.compile(rb'"((?:[^"\\]|\\.)*)"|([^\s"]+)')


def parse_labels(raw: bytes) -> list[str]:
    out = []
    for quoted, bare in _LABEL.findall(raw):
        text = quoted.replace(b'\\"', b'"').replace(b"\\\\", b"\\") if quoted else bare
        out.append(text.decode("utf-8", "replace"))
    return out


def parse_fetch(data: list[Any]) -> list[Fetched]:
    """imaplib's FETCH answer: (head, body) tuples, each message's attributes in its head
    (and, as Gmail sends them, sometimes after the body in the closing piece)."""
    out: list[Fetched] = []
    pending: tuple[bytes, bytes] | None = None

    def finish(head: bytes, body: bytes) -> None:
        uid = _UID.search(head)
        if not uid:
            return
        thrid, labels, date = _THRID.search(head), _LABELS.search(head), _DATE.search(head)
        received = None
        if date:
            try:
                received = int(parsedate_to_datetime(date.group(1).decode()).timestamp())
            except (TypeError, ValueError):
                received = None
        out.append(Fetched(uid=int(uid.group(1)), raw=body, thread=int(thrid.group(1)) if thrid else None,
                           labels=parse_labels(labels.group(1)) if labels else [], received=received))

    for part in data:
        if isinstance(part, tuple):
            if pending:
                finish(*pending)
            pending = (part[0], part[1])
        elif isinstance(part, bytes) and pending is not None:
            # The rest of the message's attributes, after its literal: ")" or " UID 5)".
            finish(pending[0] + b" " + part, pending[1])
            pending = None
    if pending:
        finish(*pending)
    return out


def check(address: str, password: str, host: str = GMAIL_HOST) -> str:
    """Sign in once, as adding an account does: the mailbox it would read. Raises
    MailUnavailable with what to do when it can't."""
    with Session(host, address, password) as session:
        return session.mailbox()
