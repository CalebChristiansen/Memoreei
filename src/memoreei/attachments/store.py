"""The attachments table and the copies kept of them, in memoreei.db.

An attachment is queued once (by its id, so a source that offers it twice queues it once),
read by the worker, and then either done (its words are memories), failed (tried again at
later syncs, a few times), or skipped (nothing to read in it, or too big to keep and read).
"""
from __future__ import annotations

import json
import mimetypes
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memoreei.storage.database import ATTACHMENT_MARK, Database

CHUNK = 1024 * 1024
MAX_TRIES = 4

# Kinds, by what is done with them.
IMAGE, VIDEO, AUDIO, DOCUMENT, OTHER = "image", "video", "audio", "document", "other"

_DOCUMENT_TYPES = {
    "application/pdf", "application/rtf", "text/rtf", "application/json", "application/xml",
    "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
    "application/vnd.oasis.opendocument.text", "application/vnd.oasis.opendocument.spreadsheet",
    "application/vnd.oasis.opendocument.presentation",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/x-iwork-pages-sffpages", "application/vnd.apple.pages",
}
_EXTRA_TYPES = {
    ".heic": "image/heic", ".heif": "image/heif", ".webp": "image/webp", ".m4a": "audio/mp4",
    ".caf": "audio/x-caf", ".amr": "audio/amr", ".opus": "audio/ogg", ".ogg": "audio/ogg",
    ".mov": "video/quicktime", ".md": "text/markdown", ".pages": "application/vnd.apple.pages",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".vcf": "text/vcard", ".ics": "text/calendar",
}


def guess_mime(name: str | None, mime: str | None = None) -> str:
    """The attachment's type: what the app said, else from its name."""
    mime = (mime or "").split(";")[0].strip().lower()
    if mime and mime not in ("application/octet-stream", "binary/octet-stream"):
        return mime
    suffix = Path(name or "").suffix.lower()
    return _EXTRA_TYPES.get(suffix) or mimetypes.guess_type(name or "")[0] or mime or ""


def kind_of(mime: str) -> str:
    if mime.startswith("image/"):
        return IMAGE
    if mime.startswith("video/"):
        return VIDEO
    if mime.startswith("audio/"):
        return AUDIO
    if mime.startswith("text/") or mime in _DOCUMENT_TYPES:
        return DOCUMENT
    return OTHER


@dataclass
class Attachment:
    """One attachment, as a source offers it and as the worker reads it."""
    id: str               # its message's source_id + ':att:' + the app's id for it
    platform: str         # a source prefix: imessage, whatsapp, signal, email, …
    source: str           # the chat (or thread) its message is in
    message_id: str       # the message's source_id
    name: str | None
    mime: str
    ts: int
    sender: str
    size: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)      # for its memories: chat_name, …
    locator: dict[str, Any] = field(default_factory=dict)   # where its bytes are read from
    kind: str = ""
    state: str = "pending"
    stored: int = 0
    tries: int = 0
    note: str | None = None
    data: bytes | None = None  # bytes in hand when queued (mail); kept at once

    def __post_init__(self) -> None:
        self.mime = guess_mime(self.name, self.mime)
        self.kind = self.kind or kind_of(self.mime)


def attachment_id(message_source_id: str, app_id: object) -> str:
    return f"{message_source_id}{ATTACHMENT_MARK}{app_id}"


def _conn(db: Database) -> Any:
    assert db._db is not None
    return db._db


async def queue(db: Database, attachments: list[Attachment]) -> int:
    """Queue attachments not queued before. Bytes that came with one are kept now.
    Returns how many were new."""
    conn = _conn(db)
    now = int(time.time())
    added = 0
    for att in attachments:
        cursor = await conn.execute(
            "INSERT INTO attachments (id, platform, source, message_id, name, mime, kind, size, ts, "
            "sender, meta, locator, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO NOTHING",
            (att.id, att.platform, att.source, att.message_id, att.name, att.mime, att.kind,
             att.size if att.size is not None else (len(att.data) if att.data is not None else None),
             att.ts, att.sender, json.dumps(att.meta), json.dumps(att.locator), now),
        )
        if cursor.rowcount == 1:
            added += 1
            if att.data is not None:
                await _write_data(conn, att.id, att.data)
    await conn.commit()
    return added


async def _write_data(conn: Any, attachment_id: str, data: bytes) -> None:
    await conn.execute("DELETE FROM attachment_data WHERE attachment_id = ?", (attachment_id,))
    await conn.executemany(
        "INSERT INTO attachment_data (attachment_id, seq, data) VALUES (?, ?, ?)",
        [(attachment_id, i // CHUNK, data[i:i + CHUNK]) for i in range(0, len(data), CHUNK)] or
        [(attachment_id, 0, b"")],
    )
    await conn.execute("UPDATE attachments SET stored = ? WHERE id = ?", (len(data), attachment_id))


async def keep(db: Database, attachment_id: str, data: bytes) -> None:
    """Keep a copy of an attachment's bytes."""
    conn = _conn(db)
    await _write_data(conn, attachment_id, data)
    await conn.commit()


async def read_data(db: Database, attachment_id: str) -> bytes | None:
    """The copy kept of an attachment, or None if none was."""
    conn = _conn(db)
    async with conn.execute(
        "SELECT data FROM attachment_data WHERE attachment_id = ? ORDER BY seq", (attachment_id,)
    ) as cursor:
        rows = await cursor.fetchall()
    if not rows:
        return None
    return b"".join(bytes(r[0]) for r in rows)


def _row(row: Any) -> Attachment:
    return Attachment(
        id=row["id"], platform=row["platform"], source=row["source"], message_id=row["message_id"],
        name=row["name"], mime=row["mime"] or "", ts=row["ts"], sender=row["sender"] or "",
        size=row["size"], meta=json.loads(row["meta"] or "{}"), locator=json.loads(row["locator"] or "{}"),
        kind=row["kind"], state=row["state"], stored=row["stored"], tries=row["tries"], note=row["note"],
    )


async def get(db: Database, attachment_id: str) -> Attachment | None:
    async with _conn(db).execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)) as cursor:
        row = await cursor.fetchone()
    return _row(row) if row else None


async def to_do(db: Database, platforms: list[str], limit: int = 20) -> list[Attachment]:
    """What's left to read from these sources, newest first: never tried, then retries."""
    if not platforms:
        return []
    marks = ",".join("?" * len(platforms))
    async with _conn(db).execute(
        f"SELECT * FROM attachments WHERE platform IN ({marks}) AND "
        f"(state = 'pending' OR (state = 'failed' AND tries < ?)) ORDER BY tries, ts DESC LIMIT ?",
        (*platforms, MAX_TRIES, limit),
    ) as cursor:
        return [_row(r) for r in await cursor.fetchall()]


async def finish(db: Database, attachment_id: str, state: str, note: str | None = None,
                 chars: int | None = None) -> None:
    conn = _conn(db)
    await conn.execute(
        "UPDATE attachments SET state = ?, note = ?, chars = ?, done_at = ?, "
        "tries = tries + (CASE WHEN ? = 'failed' THEN 1 ELSE 0 END) WHERE id = ?",
        (state, note, chars, int(time.time()), state, attachment_id),
    )
    await conn.commit()


async def retry_failed(db: Database) -> int:
    """Give every failed attachment its tries back: after the OCR or speech model it lacked
    has arrived, say. Recordings skipped as untranscribable are tried again too (an early
    build skipped every one, for a PyAV incompatibility since fixed)."""
    conn = _conn(db)
    cursor = await conn.execute(
        "UPDATE attachments SET tries = 0, state = 'pending' WHERE state = 'failed' "
        "OR (state = 'skipped' AND kind IN ('audio', 'video') "
        "AND note LIKE 'the recording couldn''t be %')")
    await conn.commit()
    return cursor.rowcount


async def checkpoint(db: Database, scanner: str) -> int:
    async with _conn(db).execute(
        "SELECT position FROM attachment_checkpoint WHERE scanner = ?", (scanner,)
    ) as cursor:
        row = await cursor.fetchone()
    return int(row[0]) if row else 0


async def set_checkpoint(db: Database, scanner: str, position: int) -> None:
    conn = _conn(db)
    await conn.execute(
        "INSERT INTO attachment_checkpoint (scanner, position, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(scanner) DO UPDATE SET position = excluded.position, updated_at = excluded.updated_at",
        (scanner, position, int(time.time())),
    )
    await conn.commit()


async def stats(db: Database) -> dict[str, dict[str, int]]:
    """By source prefix: how many attachments are done, waiting, failed and skipped, how
    many were kept, and the bytes kept."""
    out: dict[str, dict[str, int]] = {}
    async with _conn(db).execute(
        "SELECT platform, state, count(*), coalesce(sum(stored), 0), sum(stored > 0) "
        "FROM attachments GROUP BY platform, state"
    ) as cursor:
        for platform, state, n, kept_bytes, kept in await cursor.fetchall():
            row = out.setdefault(platform, {"done": 0, "pending": 0, "failed": 0, "skipped": 0,
                                            "kept": 0, "bytes": 0})
            row[state] = n
            row["kept"] += int(kept or 0)
            row["bytes"] += int(kept_bytes)
    return out


async def list_for_message(db: Database, message_source_id: str) -> list[Attachment]:
    async with _conn(db).execute(
        "SELECT * FROM attachments WHERE message_id = ? ORDER BY id", (message_source_id,)
    ) as cursor:
        return [_row(r) for r in await cursor.fetchall()]


def chunks(text: str, size: int) -> Iterator[str]:
    """*text* in pieces of about *size* characters, cut at a paragraph or a line where it
    can be."""
    text = text.strip()
    while text:
        if len(text) <= size:
            yield text
            return
        cut = text.rfind("\n\n", size // 2, size)
        if cut < 0:
            cut = text.rfind("\n", size // 2, size)
        if cut < 0:
            cut = text.rfind(" ", size // 2, size)
        if cut < 0:
            cut = size
        yield text[:cut].strip()
        text = text[cut:].strip()
