"""One email, from raw RFC 822 bytes to what memoreei keeps of it.

Every mail reader (Apple Mail's files, Thunderbird's, IMAP) hands raw messages here, so
mail comes out the same whichever way it arrived. Attachments are listed (name, type,
size), never read. Quoted replies are cut, so a thread doesn't repeat itself in every
message.
"""
from __future__ import annotations

import email
import email.header
import email.policy
import hashlib
import re
from dataclasses import dataclass, field
from email.message import Message
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from typing import Any

from memoreei.connectors.email_connector import _strip_html

MAX_BODY_CHARS = 4000

# "On Tue, 3 Mar 2026 at 09:14, Sam <sam@example.com> wrote:", Outlook's "From: … Sent:"
# block, and the separators mail apps put above a forwarded or quoted message.
_QUOTE_STARTS = re.compile(
    r"^(On .{1,200}wrote:\s*$"
    r"|-{2,}\s*Original Message\s*-{2,}"
    r"|_{10,}\s*$"
    r"|From: .+\n(Sent|Date): )",
    re.MULTILINE | re.IGNORECASE,
)
_REPLY_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv)\s*(\[\d+\])?\s*:\s*)+", re.IGNORECASE)


@dataclass
class ParsedMail:
    message_id: str
    subject: str
    from_name: str
    from_addr: str
    to: list[str]                       # "Name <addr>" or bare addresses, as written
    cc: list[str]
    addresses: list[str]                # every address it was from or to, lower case
    ts: int | None
    body: str
    references: list[str]               # Message-IDs, oldest first
    attachments: list[dict[str, Any]] = field(default_factory=list)
    bulk: bool = False
    # Beside attachments, one each: the bytes (empty when the mail app kept them apart),
    # and whether it's drawn inside the message (a logo, a signature's picture).
    attachment_data: list[bytes] = field(default_factory=list, repr=False)
    attachment_inline: list[bool] = field(default_factory=list, repr=False)

    @property
    def thread_root(self) -> str:
        """The first message of its thread, by its headers: the standard way to thread mail."""
        return self.references[0] if self.references else self.message_id


def decode(raw: str | None) -> str:
    if not raw:
        return ""
    try:
        parts = email.header.decode_header(str(raw))
    except Exception:
        return str(raw).strip()
    out = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            try:
                out.append(chunk.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                out.append(chunk.decode("utf-8", errors="replace"))
        else:
            out.append(chunk)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def thread_subject(subject: str) -> str:
    """The subject without "Re:" and "Fwd:", for naming a thread."""
    return _REPLY_PREFIX.sub("", subject).strip() or "(no subject)"


def cut_quoted(text: str) -> str:
    """The new part of a reply: everything before the quoted message, without ">" lines.

    A forward keeps what it forwards: that's usually the point of it, and it isn't
    stored anywhere else.
    """
    match = _QUOTE_STARTS.search(text)
    if match and match.start() > 0 and "forwarded message" not in text[:match.start()][-200:].lower():
        text = text[:match.start()]
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(">")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _payload_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _body_and_attachments(msg: Message) -> tuple[str, list[dict[str, Any]], list[bytes], list[bool]]:
    plain: list[str] = []
    html: list[str] = []
    attachments: list[dict[str, Any]] = []
    data: list[bytes] = []
    inline: list[bool] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disposition = str(part.get("Content-Disposition", "")).lower()
        filename = part.get_filename()
        if filename or "attachment" in disposition:
            payload = part.get_payload(decode=True)
            attachments.append({"name": decode(filename) or "(unnamed)", "type": ctype,
                                "size": len(payload) if isinstance(payload, bytes) else None})
            data.append(payload if isinstance(payload, bytes) else b"")
            inline.append("attachment" not in disposition and bool(part.get("Content-ID"))
                          and ctype.startswith("image/"))
            continue
        if ctype == "text/plain":
            plain.append(_payload_text(part))
        elif ctype == "text/html":
            html.append(_payload_text(part))
    if any(p.strip() for p in plain):
        body = "\n".join(plain)
    elif html:
        body = _strip_html("\n".join(html))
    else:
        body = ""
    return body, attachments, data, inline


def _ids(value: str | None) -> list[str]:
    return re.findall(r"<[^<>\s]+>", value or "")


def is_bulk(msg: Message) -> bool:
    """Newsletters, notifications and the like: a list's unsubscribe link, or "bulk"."""
    if msg.get("List-Unsubscribe") or msg.get("List-Id"):
        return True
    return str(msg.get("Precedence", "")).strip().lower() in ("bulk", "list", "junk")


def parse(raw: bytes, keep_files: bool = False) -> ParsedMail | None:
    """A message's raw bytes as a ParsedMail, or None if there's nothing to keep. With
    *keep_files*, its attachments' bytes come too (memoreei.attachments)."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    except Exception:
        return None
    subject = decode(msg.get("Subject"))
    from_name, from_addr = parseaddr(decode(msg.get("From")))
    to = [decode(v) for v in msg.get_all("To", [])]
    cc = [decode(v) for v in msg.get_all("Cc", [])]
    addresses = sorted({a.lower() for _, a in getaddresses([decode(msg.get("From")), *to, *cc])
                        if "@" in a})
    ts = None
    if msg.get("Date"):
        try:
            ts = int(parsedate_to_datetime(str(msg.get("Date"))).timestamp())
        except Exception:
            ts = None
    body, attachments, data, inline = _body_and_attachments(msg)
    body = cut_quoted(body)
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "… [truncated]"
    message_id = (_ids(msg.get("Message-ID")) or [""])[0]
    if not message_id:
        # No Message-ID: one made from what identifies it, so a second copy matches.
        seed = "\n".join([from_addr, str(msg.get("Date", "")), subject, body[:200]])
        message_id = "<" + hashlib.sha256(seed.encode()).hexdigest()[:32] + "@memoreei.invalid>"
    references = _ids(msg.get("References")) or _ids(msg.get("In-Reply-To"))
    if not (subject or body or attachments):
        return None
    return ParsedMail(
        message_id=message_id, subject=subject, from_name=from_name.strip().strip('"'),
        from_addr=from_addr.lower(), to=to, cc=cc, addresses=addresses, ts=ts, body=body,
        references=references, attachments=attachments, bulk=is_bulk(msg),
        attachment_data=data if keep_files else [], attachment_inline=inline,
    )
