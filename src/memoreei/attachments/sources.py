"""Where each source's attachments are found, and how they are queued.

The apps that keep a database on this computer (Messages, WhatsApp for Mac, Signal
Desktop) are looked through apart from their messages, each with its own position, so
turning attachments on reads a source's whole history and not only what comes next. Mail
queues its attachments as it reads each message (connectors/mail/sync.py), with their
bytes, which are in the message itself.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from memoreei.attachments import enabled
from memoreei.attachments.store import (
    Attachment,
    attachment_id,
    checkpoint,
    queue,
    set_checkpoint,
)
from memoreei.storage.database import Database


def _from_row(platform: str, row: dict[str, Any], locator: dict[str, Any]) -> Attachment:
    return Attachment(
        id=attachment_id(row["message_id"], row["id"]), platform=platform, source=row["source"],
        message_id=row["message_id"], name=row.get("name"), mime=row.get("mime") or "",
        ts=row["ts"], sender=row["sender"], size=row.get("size"), meta=row.get("meta") or {},
        locator=locator,
    )


async def _scan_rows(db: Database, scanner: str, platform: str,
                     read: Callable[[int], tuple[list[dict[str, Any]], int]]) -> int:
    """Queue what *read* finds after the scanner's position, a batch at a time."""
    position = await checkpoint(db, scanner)
    queued = 0
    while True:
        rows, last = await asyncio.to_thread(read, position)
        if last <= position:
            break
        found = [_from_row(platform, r, {"path": r["path"]}) for r in rows if not r.get("skip")]
        queued += await queue(db, found)
        position = last
        await set_checkpoint(db, scanner, position)
    return queued


async def scan_imessage(db: Database) -> int:
    from memoreei.config import get_config
    from memoreei.connectors.imessage_connector import _get_db_path, attachment_rows

    if sys.platform != "darwin" or not get_config().imessage_db_path:
        return 0
    db_path = _get_db_path()

    def read(after: int) -> tuple[list[dict[str, Any]], int]:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = attachment_rows(conn, after)
        finally:
            conn.close()
        return rows, max((r["rowid"] for r in rows), default=after)

    return await _scan_rows(db, "imessage", "imessage", read)


async def scan_whatsapp(db: Database) -> int:
    from memoreei.config import get_config
    from memoreei.connectors.whatsapp import ChatStorageReader, get_db_path
    from memoreei.connectors.whatsapp.chatstorage import media_rows

    if not get_config().whatsapp_db_path:
        return 0
    reader = ChatStorageReader(get_db_path())

    def read(after: int) -> tuple[list[dict[str, Any]], int]:
        with reader:
            rows = media_rows(reader, after)
        return rows, max((r["rowid"] for r in rows), default=after)

    return await _scan_rows(db, f"whatsapp:{reader.db_path}", "whatsapp", read)


async def scan_signal(db: Database) -> int:
    from memoreei.config import get_config
    from memoreei.connectors.signal import _db_path, signal_dir
    from memoreei.connectors.signal.reader import SignalReader
    from memoreei.connectors.signal.sync import source_for

    key = get_config().signal_db_key
    if not key or not _db_path().exists():
        return 0
    position = await checkpoint(db, "signal")
    queued = 0
    root = str(signal_dir())
    while True:
        def read(after: int) -> tuple[list[dict[str, Any]], int]:
            with SignalReader(_db_path(), key) as reader:
                return reader.attachment_rows(after)

        rows, last = await asyncio.to_thread(read, position)
        if last <= position:
            break
        found = []
        for r in rows:
            source = source_for(r["chat"].id)
            message_id = f"{source}:{r['message_id']}"
            meta = {"chat_id": r["chat"].id, "chat_name": r["chat"].name, "is_group": r["chat"].is_group,
                    "is_from_me": r["from_me"], "label": r["label"]}
            if r.get("sender_phone"):
                meta["sender_phone"] = r["sender_phone"]
            found.append(Attachment(
                id=attachment_id(message_id, r["id"]), platform="signal", source=source,
                message_id=message_id, name=r.get("name"), mime=r.get("mime") or "", ts=r["ts"],
                sender=r["sender"], size=r.get("size"), meta=meta,
                locator={"signal_dir": root, "path": r["path"], "local_key": r.get("local_key"),
                         "size": r.get("size")},
            ))
        queued += await queue(db, found)
        position = last
        await set_checkpoint(db, "signal", position)
    return queued


SCANNERS: dict[str, Callable[[Database], Awaitable[int]]] = {
    "imessage": scan_imessage,
    "whatsapp": scan_whatsapp,
    "signal": scan_signal,
}


async def scan(db: Database) -> dict[str, Any]:
    """Queue what's new in every source attachments are on for. Never raises: one
    source's trouble is in its entry."""
    out: dict[str, Any] = {}
    for platform, scanner in SCANNERS.items():
        if not enabled(platform):
            continue
        try:
            out[platform] = await scanner(db)
        except Exception as exc:
            print(f"[attachments] Couldn't look through {platform}'s attachments: {exc}", file=sys.stderr)
            out[platform] = {"error": str(exc)}
    return out


# -- Mail -------------------------------------------------------------------------------

def mail_attachments(parsed: Any, source: str, message_id: str, sender: str, ts: int,
                     meta: dict[str, Any], emlx: Path | None = None) -> list[Attachment]:
    """A mail message's attachments, with their bytes. Apple Mail keeps a big message's
    attachments beside it (a .partial.emlx): those are read from there."""
    found: list[Attachment] = []
    inline = parsed.attachment_inline or [False] * len(parsed.attachments)
    for n, (info, data, drawn) in enumerate(zip(parsed.attachments, parsed.attachment_data, inline)):
        if drawn:
            continue  # a logo or a signature's picture, drawn in the message
        locator: dict[str, Any] = {}
        if not data and emlx is not None:
            beside = _beside(emlx, info.get("name"))
            if beside is None:
                continue
            locator = {"path": str(beside)}
            data = None
        elif not data:
            continue
        found.append(Attachment(
            id=attachment_id(message_id, n), platform="email", source=source, message_id=message_id,
            name=info.get("name"), mime=info.get("type") or "", ts=ts, sender=sender,
            size=info.get("size") or (len(data) if data else None), meta=meta, locator=locator, data=data,
        ))
    return found


def _beside(emlx: Path, name: str | None) -> Path | None:
    """…/Messages/123.partial.emlx keeps its attachments in …/Attachments/123/<part>/<name>."""
    number = emlx.name.split(".")[0]
    folder = emlx.parent.parent / "Attachments" / number
    if not name or not folder.is_dir():
        return None
    for candidate in folder.rglob("*"):
        if candidate.is_file() and candidate.name == name:
            return candidate
    return None
