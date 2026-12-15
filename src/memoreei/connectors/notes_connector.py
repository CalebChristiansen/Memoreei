"""Apple Notes, read from Notes' own database on this Mac (read-only).

Notes keeps every note it syncs, iCloud and "On My Mac" alike, in one Core Data store:

    ~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite

Notes, folders and accounts share one table, ZICCLOUDSYNCINGOBJECT, told apart by which
columns are set: an account has ZNAME, a folder ZTITLE2 (with ZOWNER, its account, and
ZPARENT), a note ZTITLE1 and ZFOLDER. A note's words are in ZICNOTEDATA.ZDATA, gzipped,
as a protobuf whose plain text is at field 2 → 3 → 2 (document → note → text). Reading
that one string needs no protobuf library. Column names that moved between macOS
releases (the creation date) are looked up rather than assumed; the account comes from
the note's folder, whose column never moved.

A note isn't a message: it is one document that changes in place. So each note is cut
into chunks the embedder can read whole, stored as ``notes:<account>/<folder>`` with
source_id ``…:<note uuid>@<modified>#<n>``. The modification time in the id makes an
edit a new set of chunks: they are stored and the old set is deleted. A note that goes
to Recently Deleted, or out of the file, is marked "deleted in Apple Notes"
(memoreei.marks), or deleted here too when MEMOREEI_MIRROR_DELETIONS names notes.

Locked notes are encrypted with their own password: only their title is kept.
Notes kept in a Gmail or other mail account aren't here at all; they are mail, in that
account's Notes folder.
"""
from __future__ import annotations

import gzip
import os
import re
import sqlite3
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from ulid import ULID

from memoreei import marks
from memoreei.storage.database import Database
from memoreei.storage.models import MemoryItem

SOURCE_PREFIX = "notes"
DEFAULT_MAC_PATH = "~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite"
APPLE_EPOCH_OFFSET = 978307200  # seconds from 1970-01-01 to 2001-01-01
CHUNK_CHARS = 1500
ATTACHMENT = "￼"  # where a drawing, table or file sits in the text


def get_db_path() -> str:
    """NOTES_DB_PATH, or where Notes keeps its notes on a Mac."""
    return str(Path(os.environ.get("NOTES_DB_PATH") or DEFAULT_MAC_PATH).expanduser())


def mac_app_present() -> bool:
    return sys.platform == "darwin" and Path(DEFAULT_MAC_PATH).expanduser().exists()


# ── The body ─────────────────────────────────────────────────────────────────


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def _field(data: bytes, number: int) -> bytes | None:
    """The first length-delimited field *number* in one protobuf message, or None."""
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        wire, field = key & 7, key >> 3
        if wire == 0:
            _, pos = _varint(data, pos)
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        elif wire == 2:
            length, pos = _varint(data, pos)
            if pos + length > len(data):
                raise ValueError("truncated field")
            if field == number:
                return data[pos:pos + length]
            pos += length
        else:
            raise ValueError(f"unsupported wire type {wire}")
    return None


def note_text(zdata: bytes | None) -> str | None:
    """A note's plain text from its ZDATA, or None if it isn't a readable body (a
    locked note's is encrypted, not gzip)."""
    if not zdata or zdata[:2] != b"\x1f\x8b":
        return None
    try:
        proto = gzip.decompress(zdata)
        document = _field(proto, 2)
        note = _field(document, 3) if document is not None else None
        text = _field(note, 2) if note is not None else None
    except (OSError, EOFError, ValueError):
        return None
    if text is None:
        return None
    text = text.decode("utf-8", errors="replace").replace(ATTACHMENT, "")
    return text.replace(" ", "\n").replace("\r\n", "\n")


def chunks(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Cut *text* at blank lines, then lines, then words, into pieces of at most *limit*."""
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []
    pieces: list[str] = []
    current = ""
    for para in _split(text, limit):
        joined = f"{current}\n\n{para}" if current else para
        if len(joined) <= limit:
            current = joined
        else:
            if current:
                pieces.append(current)
            current = para
    if current:
        pieces.append(current)
    return pieces


def _split(text: str, limit: int) -> Iterator[str]:
    """Paragraphs no longer than *limit*, splitting long ones at lines, then words."""
    for para in text.split("\n\n"):
        if len(para) <= limit:
            yield para
            continue
        line_buf = ""
        for line in para.split("\n"):
            while len(line) > limit:
                cut = line.rfind(" ", 0, limit)
                cut = cut if cut > limit // 2 else limit
                if line_buf:
                    yield line_buf
                    line_buf = ""
                yield line[:cut].rstrip()
                line = line[cut:].lstrip()
            joined = f"{line_buf}\n{line}" if line_buf else line
            if len(joined) <= limit:
                line_buf = joined
            else:
                yield line_buf
                line_buf = line
        if line_buf:
            yield line_buf


# ── The database ─────────────────────────────────────────────────────────────


@dataclass
class Note:
    pk: int
    uuid: str
    title: str
    folder: str        # "iCloud/Trips/Caving"
    created: int | None
    modified: int      # unix seconds
    version: str       # changes whenever the note does
    locked: bool
    deleted: bool      # in Recently Deleted, or marked for deletion

    @property
    def source(self) -> str:
        return f"{SOURCE_PREFIX}:{self.folder}"


def _apple(value: Any) -> float | None:
    try:
        return float(value) + APPLE_EPOCH_OFFSET if value is not None else None
    except (TypeError, ValueError):
        return None


def _version(modified: float, folder: str, locked: bool) -> str:
    """Changes whenever what memoreei stores of a note would: its words and title (the
    modification time), the folder it was moved to, and whether it is locked."""
    return f"{int(modified * 1000)}.{zlib.crc32(f'{folder}|{locked}'.encode()) & 0xFFFF:04x}"


class NoteStoreReader:
    """NoteStore.sqlite, opened read-only. Notes can keep writing while this reads."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.conn: sqlite3.Connection | None = None

    def open(self) -> "NoteStoreReader":
        if not self.path.exists():
            raise sqlite3.OperationalError("unable to open database file")
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            self._cols = {r[1] for r in conn.execute("PRAGMA table_info(ZICCLOUDSYNCINGOBJECT)")}
            conn.execute("SELECT ZNOTE, ZDATA FROM ZICNOTEDATA LIMIT 0")
            if not {"ZTITLE1", "ZFOLDER", "ZIDENTIFIER", "ZTITLE2"} <= self._cols:
                raise sqlite3.DatabaseError("not a Notes database this version of memoreei reads")
        except sqlite3.Error:
            conn.close()
            raise
        self.conn = conn
        return self

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> "NoteStoreReader":
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _col(self, *names: str) -> str:
        for name in names:
            if name in self._cols:
                return f"o.{name}"
        return "NULL"

    def _folders(self) -> tuple[dict[int, str], set[int]]:
        """Each folder's path, account first, and which folders are Recently Deleted."""
        assert self.conn is not None
        accounts = {
            r["Z_PK"]: r["ZNAME"]
            for r in self.conn.execute(
                "SELECT Z_PK, ZNAME FROM ZICCLOUDSYNCINGOBJECT WHERE ZNAME IS NOT NULL")
        }
        folder_type = self._col("ZFOLDERTYPE").replace("o.", "")
        owner = "ZOWNER" if "ZOWNER" in self._cols else "NULL"
        parent = "ZPARENT" if "ZPARENT" in self._cols else "NULL"
        rows = {
            r["Z_PK"]: r
            for r in self.conn.execute(
                f"SELECT Z_PK, ZTITLE2, {owner} AS owner, {parent} AS parent, ZIDENTIFIER, "
                f"{folder_type} AS type FROM ZICCLOUDSYNCINGOBJECT WHERE ZTITLE2 IS NOT NULL")
        }
        paths: dict[int, str] = {}
        trash: set[int] = set()
        for pk, row in rows.items():
            names, seen, node = [], set(), row
            account = None
            while node is not None and node["Z_PK"] not in seen:
                seen.add(node["Z_PK"])
                names.append((node["ZTITLE2"] or "Notes").replace("/", "∕"))
                account = account or node["owner"]
                node = rows.get(node["parent"]) if node["parent"] is not None else None
            account_name = accounts.get(account) or "Notes"
            paths[pk] = "/".join([account_name, *reversed(names)])
            if row["type"] == 1 or str(row["ZIDENTIFIER"] or "").startswith("TrashFolder"):
                trash.add(pk)
        return paths, trash

    def notes(self) -> list[Note]:
        """Every note in the file, Recently Deleted's included, without their bodies."""
        assert self.conn is not None
        paths, trash = self._folders()
        created = self._col("ZCREATIONDATE3", "ZCREATIONDATE1", "ZCREATIONDATE")
        modified = self._col("ZMODIFICATIONDATE1", "ZMODIFICATIONDATE")
        locked = self._col("ZISPASSWORDPROTECTED")
        gone = self._col("ZMARKEDFORDELETION")
        found = []
        for r in self.conn.execute(
            f"SELECT o.Z_PK AS pk, o.ZIDENTIFIER AS uuid, o.ZTITLE1 AS title, o.ZFOLDER AS folder, "
            f"{created} AS created, {modified} AS modified, {locked} AS locked, {gone} AS gone "
            "FROM ZICCLOUDSYNCINGOBJECT o WHERE o.ZTITLE1 IS NOT NULL AND o.ZIDENTIFIER IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM ZICNOTEDATA d WHERE d.ZNOTE = o.Z_PK)"
        ):
            mod = _apple(r["modified"]) or _apple(r["created"]) or 0.0
            made = _apple(r["created"])
            found.append(Note(
                pk=r["pk"],
                uuid=r["uuid"],
                title=(r["title"] or "").strip() or "Untitled",
                folder=paths.get(r["folder"], "Notes/Notes"),
                created=int(made) if made else None,
                modified=int(mod),
                version=_version(mod, paths.get(r["folder"], ""), bool(r["locked"])),
                locked=bool(r["locked"]),
                deleted=bool(r["gone"]) or r["folder"] in trash,
            ))
        return found

    def body(self, note: Note) -> str | None:
        assert self.conn is not None
        row = self.conn.execute(
            "SELECT ZDATA FROM ZICNOTEDATA WHERE ZNOTE = ? AND ZDATA IS NOT NULL", (note.pk,)
        ).fetchone()
        return note_text(row["ZDATA"]) if row else None


# ── Into memory ──────────────────────────────────────────────────────────────


def to_items(note: Note, text: str | None) -> list[MemoryItem]:
    """The chunks a note is stored as. The title leads each, so a hit says which note."""
    body = text or ""
    first, _, rest = body.partition("\n")
    if first.strip() == note.title:
        body = rest  # Notes' title is the body's first line
    if note.locked:
        parts = ["[Locked note: only its title can be read]"]
    else:
        parts = chunks(body) or [""]
    now = int(time.time())
    items = []
    for n, part in enumerate(parts):
        heading = note.title if n == 0 else f"{note.title} (continued)"
        items.append(MemoryItem(
            id=str(ULID()),
            source=note.source,
            source_id=f"{note.source}:{note.uuid}@{note.version}#{n}",
            content=f"{heading}\n{part}".strip(),
            summary=None,
            participants=["me"],
            ts=note.modified,
            ingested_at=now,
            metadata={
                "note_uuid": note.uuid,
                "title": note.title,
                "folder": note.folder,
                "created": note.created,
                "part": n + 1,
                "parts": len(parts),
                **({"locked": True} if note.locked else {}),
            },
        ))
    return items


def _parse(message_id: str) -> tuple[str, str]:
    """"<uuid>@<version>#<n>" → (uuid, version)."""
    head = message_id.rsplit("#", 1)[0]
    uuid, _, version = head.rpartition("@")
    return uuid, version


async def sync_reader(db: Database, embedder: Any, reader: NoteStoreReader) -> dict[str, int]:
    """Store new and edited notes, retire old versions, and mark what Notes deleted."""
    counts = {"synced": 0, "notes": 0, "updated": 0, "locked": 0, "marked": 0, "removed": 0}
    mirror = marks.mirrors(SOURCE_PREFIX)
    if mirror:
        counts["removed"] += await db.delete_marked(SOURCE_PREFIX)

    held = await db.own_message_ids(SOURCE_PREFIX)
    by_note: dict[str, dict[str, dict[str, bool]]] = {}  # uuid → version → id → gone
    for mid, is_gone in held.items():
        uuid, version = _parse(mid)
        by_note.setdefault(uuid, {}).setdefault(version, {})[mid] = is_gone

    all_notes = reader.notes()
    live = {n.uuid: n for n in all_notes if not n.deleted}

    for note in live.values():
        versions = by_note.get(note.uuid, {})
        current = versions.get(note.version)
        if current and not any(current.values()):
            continue  # stored, and unchanged
        items = to_items(note, None if note.locked else reader.body(note))
        embeddings = await embedder.embed([item.content for item in items])
        for item, emb in zip(items, embeddings):
            item.embedding = emb
        # Its older versions go, and so does this one if it was marked gone and came back.
        await db.delete_own(SOURCE_PREFIX, [mid for ids in versions.values() for mid in ids])
        await db.bulk_insert(items)
        counts["synced"] += len(items)
        counts["notes"] += 1
        counts["updated"] += bool(versions)
        counts["locked"] += note.locked

    vanished = [
        mid
        for uuid, versions in by_note.items() if uuid not in live
        for ids in versions.values() for mid, is_gone in ids.items() if not is_gone
    ]
    if vanished:
        held_notes = len(by_note)
        gone_notes = len({_parse(m)[0] for m in vanished})
        if marks.too_many(gone_notes, held_notes):
            print(f"memoreei: Apple Notes: {gone_notes} of {held_notes} notes are missing at once; "
                  "not marking them (a different or emptied Notes?)", file=sys.stderr)
        elif mirror:
            counts["removed"] += await db.delete_own(SOURCE_PREFIX, vanished)
        else:
            counts["marked"] += await db.mark_gone(SOURCE_PREFIX, vanished, how="deleted")
    return counts


def _cant_read(db_path: str, exc: Exception) -> str:
    """Why Notes can't be read, without its path: the network sync shows this."""
    if not Path(db_path).expanduser().exists():
        return "No Apple Notes database found. Open Notes on this Mac once, or set NOTES_DB_PATH."
    message = f"Can't open the Apple Notes database ({exc})."
    if sys.platform == "darwin":
        from memoreei.service._macos_access import how_to_grant

        message += f" Memoreei may need Full Disk Access: {how_to_grant()}."
    return message


async def sync_notes(db: Database, embedder: Any, db_path: str | None = None) -> dict:
    """Sync Apple Notes. Never raises: errors come back as a dict."""
    db_path = db_path or get_db_path()
    reader = NoteStoreReader(db_path)
    try:
        reader.open()
    except sqlite3.Error as exc:
        return {"error": _cant_read(db_path, exc), "synced": 0}
    try:
        return await sync_reader(db, embedder, reader)
    except Exception as exc:
        return {"error": str(exc), "synced": 0}
    finally:
        reader.close()
