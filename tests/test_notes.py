"""Apple Notes, read from a NoteStore.sqlite like the one Notes keeps on a Mac.

The fixture has only the columns the reader uses, in the macOS 12+ shape (ZCREATIONDATE3,
ZACCOUNT7), and bodies built the way Notes stores them: a protobuf, gzipped.
"""
from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

import pytest

from memoreei import marks
from memoreei.connectors.notes_connector import (
    APPLE_EPOCH_OFFSET,
    NoteStoreReader,
    chunks,
    note_text,
    sync_notes,
)
from memoreei.storage.models import MemoryItem
from memoreei.tools.memory_tools import MemoryTools

T0 = 795_000_000  # 2026-03-12, in seconds since 2001
CAVING = "11111111-AAAA-4000-8000-000000000001"
SHOPPING = "22222222-BBBB-4000-8000-000000000002"
DIARY = "33333333-CCCC-4000-8000-000000000003"
BINNED = "44444444-DDDD-4000-8000-000000000004"
LOCAL = "55555555-EEEE-4000-8000-000000000005"


# ── Building Notes' bodies ───────────────────────────────────────────────────


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _len_field(number: int, payload: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(payload)) + payload


def _int_field(number: int, value: int) -> bytes:
    return _varint(number << 3) + _varint(value)


def zdata(text: str) -> bytes:
    """NoteStoreProto{document(2): Document{version(2), note(3): Note{note_text(2),
    attribute_run(5)…}}}, gzipped, as Notes writes it."""
    attribute_run = _len_field(5, _int_field(1, len(text)))
    note = _len_field(2, text.encode()) + attribute_run
    document = _int_field(2, 1) + _len_field(3, note)
    return gzip.compress(_int_field(1, 0) + _len_field(2, document))


CAVING_TEXT = (
    "Caving\n"
    "Lechuguilla permit: apply by March.\n\n"
    "Gear: helmet, three lights, kneepads￼\n\n"
    "Bat survey with Hans on Saturday."
)


def _make_notestore(folder: Path) -> Path:
    db = folder / "NoteStore.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT,
            ZNAME TEXT, ZTITLE1 TEXT, ZTITLE2 TEXT, ZOWNER INTEGER, ZPARENT INTEGER,
            ZFOLDER INTEGER, ZFOLDERTYPE INTEGER, ZACCOUNT7 INTEGER,
            ZCREATIONDATE3 TIMESTAMP, ZMODIFICATIONDATE1 TIMESTAMP,
            ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER,
            ZNEEDSTOFETCHUSERSPECIFICRECORDASSETS INTEGER);
        CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB);
        """
    )
    objects = [
        # accounts
        (1, "acct-icloud", "iCloud", None, None, None, None, None, None, None, None, None, 0, 0),
        (2, "LocalAccount", "On My Mac", None, None, None, None, None, None, None, None, None, 0, 0),
        # folders
        (10, "DefaultFolder-CloudKit", None, None, "Notes", 1, None, None, 0, None, None, None, 0, 0),
        (11, "f-trips", None, None, "Trips", 1, None, None, 0, None, None, None, 0, 0),
        (12, "f-caving", None, None, "Caving", 1, 11, None, 0, None, None, None, 0, 0),
        (13, "TrashFolder-CloudKit", None, None, "Recently Deleted", 1, None, None, 1, None, None, None, 0, 0),
        (14, "DefaultFolder-Local", None, None, "Notes", 2, None, None, 0, None, None, None, 0, 0),
        # notes
        (20, CAVING, None, "Caving", None, None, None, 12, None, 1, T0, T0 + 60, 0, 0),
        (21, SHOPPING, None, "Shopping", None, None, None, 10, None, 1, T0, T0 + 120, 0, 0),
        (22, DIARY, None, "Diary", None, None, None, 10, None, 1, T0, T0 + 180, 1, 0),
        (23, BINNED, None, "Old plans", None, None, None, 13, None, 1, T0, T0 + 240, 0, 0),
        (24, LOCAL, None, "Wi-Fi at the cabin", None, None, None, 14, None, 2, T0, T0 + 300, 0, 0),
        # an attachment: points at a note, has no ZTITLE1 and no note data
        (30, "att-1", None, None, None, None, None, None, None, None, T0, T0, 0, 0),
    ]
    conn.executemany(f"INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES ({','.join('?' * 14)}, NULL)", objects)
    conn.executemany(
        "INSERT INTO ZICNOTEDATA VALUES (?, ?, ?)",
        [
            (1, 20, zdata(CAVING_TEXT)),
            (2, 21, zdata("Shopping\nrope, carabiners")),
            (3, 22, b"\x00encrypted-with-the-note's-own-password"),
            (4, 23, zdata("Old plans\nthings I binned")),
            (5, 24, zdata("Wi-Fi at the cabin\nnetwork: Rosebud")),
        ],
    )
    conn.commit()
    conn.close()
    return db


@pytest.fixture
def notestore(tmp_path) -> Path:
    folder = tmp_path / "group.com.apple.notes"
    folder.mkdir()
    return _make_notestore(folder)


@pytest.fixture
def tools(temp_db, mock_embedder) -> MemoryTools:
    return MemoryTools(db=temp_db, embedder=mock_embedder)


async def _sync(tools: MemoryTools, path: Path) -> dict:
    return await sync_notes(db=tools.db, embedder=tools.embedder, db_path=str(path))


async def _stored(tools: MemoryTools) -> list[MemoryItem]:
    async with tools.db._db.execute("SELECT id FROM memories") as cursor:
        ids = [row["id"] for row in await cursor.fetchall()]
    return [item for i in ids if (item := await tools.db.get_by_id(i)) is not None]


def _by_title(items: list[MemoryItem]) -> dict[str, list[MemoryItem]]:
    out: dict[str, list[MemoryItem]] = {}
    for item in items:
        out.setdefault(item.metadata["title"], []).append(item)
    return out


def _edit(path: Path, sql: str, *args) -> None:
    conn = sqlite3.connect(path)
    conn.execute(sql, args)
    conn.commit()
    conn.close()


# ── The body ─────────────────────────────────────────────────────────────────


def test_reads_the_text_out_of_the_protobuf():
    assert note_text(zdata("Caving\nbring rope")) == "Caving\nbring rope"


def test_attachment_placeholders_are_dropped():
    assert "￼" not in note_text(zdata(CAVING_TEXT))


def test_unreadable_bodies_are_none():
    assert note_text(None) is None
    assert note_text(b"\x00encrypted") is None
    assert note_text(gzip.compress(b"\xff\xff\xff")) is None  # not a protobuf
    assert note_text(gzip.compress(b"")) is None


def test_short_text_is_one_chunk():
    assert chunks("a\n\nb") == ["a\n\nb"]


def test_long_text_is_cut_at_paragraphs():
    paras = [f"Paragraph {i}. " + "word " * 60 for i in range(20)]
    parts = chunks("\n\n".join(paras), limit=800)
    assert len(parts) > 1
    assert all(len(p) <= 800 for p in parts)
    assert "".join(parts).split() == " ".join(paras).split()  # nothing lost or reordered


def test_one_enormous_line_is_cut_at_words():
    parts = chunks("cave " * 1000, limit=500)
    assert all(len(p) <= 500 for p in parts)
    assert sum(p.count("cave") for p in parts) == 1000


# ── Syncing ──────────────────────────────────────────────────────────────────


async def test_keeps_notes_by_folder(tools, notestore):
    result = await _sync(tools, notestore)
    assert "error" not in result
    notes = _by_title(await _stored(tools))
    assert set(notes) == {"Caving", "Shopping", "Diary", "Wi-Fi at the cabin"}
    assert notes["Caving"][0].source == "notes:iCloud/Trips/Caving"
    assert notes["Shopping"][0].source == "notes:iCloud/Notes"
    assert notes["Wi-Fi at the cabin"][0].source == "notes:On My Mac/Notes"


async def test_content_leads_with_the_title_once(tools, notestore):
    await _sync(tools, notestore)
    caving = _by_title(await _stored(tools))["Caving"]
    assert len(caving) == 1
    content = caving[0].content
    assert content.startswith("Caving\nLechuguilla permit")
    assert content.count("Caving") == 1
    assert "Bat survey with Hans" in content


async def test_timestamps_are_the_last_edit(tools, notestore):
    await _sync(tools, notestore)
    caving = _by_title(await _stored(tools))["Caving"][0]
    assert caving.ts == T0 + 60 + APPLE_EPOCH_OFFSET
    assert caving.metadata["created"] == T0 + APPLE_EPOCH_OFFSET
    assert caving.participants == ["me"]


async def test_locked_notes_keep_only_their_title(tools, notestore):
    result = await _sync(tools, notestore)
    diary = _by_title(await _stored(tools))["Diary"]
    assert len(diary) == 1
    assert diary[0].metadata["locked"] is True
    assert "encrypted" not in diary[0].content
    assert result["locked"] == 1


async def test_recently_deleted_is_not_kept(tools, notestore):
    await _sync(tools, notestore)
    assert "Old plans" not in _by_title(await _stored(tools))


async def test_long_notes_become_several_parts(tools, notestore):
    long = "Survey\n" + "\n\n".join(f"Passage {i}: " + "mud " * 100 for i in range(10))
    _edit(notestore, "UPDATE ZICNOTEDATA SET ZDATA = ? WHERE ZNOTE = 21", zdata(long))
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZTITLE1 = 'Survey' WHERE Z_PK = 21")
    await _sync(tools, notestore)
    parts = sorted(_by_title(await _stored(tools))["Survey"], key=lambda i: i.metadata["part"])
    assert len(parts) > 1
    assert parts[0].content.startswith("Survey\nPassage 0")
    assert parts[1].content.startswith("Survey (continued)\n")
    assert {p.metadata["parts"] for p in parts} == {len(parts)}


async def test_second_sync_adds_nothing(tools, notestore):
    first = await _sync(tools, notestore)
    again = await _sync(tools, notestore)
    assert first["notes"] == 4
    assert again["synced"] == 0 and again["notes"] == 0
    assert len(await _stored(tools)) == 4


async def test_an_edit_replaces_the_old_text(tools, notestore):
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICNOTEDATA SET ZDATA = ? WHERE ZNOTE = 21",
          zdata("Shopping\nrope, carabiners, flapjacks"))
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZMODIFICATIONDATE1 = ? WHERE Z_PK = 21", T0 + 999)
    result = await _sync(tools, notestore)
    assert result["updated"] == 1
    shopping = _by_title(await _stored(tools))["Shopping"]
    assert len(shopping) == 1
    assert "flapjacks" in shopping[0].content
    assert shopping[0].ts == T0 + 999 + APPLE_EPOCH_OFFSET


async def test_a_move_follows_the_note(tools, notestore):
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZFOLDER = 11 WHERE Z_PK = 20")
    await _sync(tools, notestore)
    caving = _by_title(await _stored(tools))["Caving"]
    assert [c.source for c in caving] == ["notes:iCloud/Trips"]


async def test_binning_a_note_marks_it_deleted(tools, notestore):
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZFOLDER = 13 WHERE Z_PK = 21")
    result = await _sync(tools, notestore)
    assert result["marked"] == 1
    shopping = _by_title(await _stored(tools))["Shopping"][0]
    assert marks.describe(shopping.source, shopping.metadata).startswith("deleted in Apple Notes")


async def test_a_note_gone_from_the_file_is_marked_too(tools, notestore):
    await _sync(tools, notestore)
    _edit(notestore, "DELETE FROM ZICCLOUDSYNCINGOBJECT WHERE Z_PK = 21")
    assert (await _sync(tools, notestore))["marked"] == 1


async def test_a_restored_note_comes_back_unmarked(tools, notestore):
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZMARKEDFORDELETION = 1 WHERE Z_PK = 21")
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZMARKEDFORDELETION = 0 WHERE Z_PK = 21")
    await _sync(tools, notestore)
    shopping = _by_title(await _stored(tools))["Shopping"]
    assert len(shopping) == 1
    assert marks.gone(shopping[0].metadata) is None


async def test_mirroring_deletes_instead(tools, notestore, monkeypatch):
    monkeypatch.setattr(marks, "mirrors", lambda platform: platform == "notes")
    await _sync(tools, notestore)
    _edit(notestore, "UPDATE ZICCLOUDSYNCINGOBJECT SET ZFOLDER = 13 WHERE Z_PK = 21")
    assert (await _sync(tools, notestore))["removed"] == 1
    assert "Shopping" not in _by_title(await _stored(tools))


async def test_never_writes_to_notes(tools, notestore):
    before = notestore.read_bytes()
    await _sync(tools, notestore)
    assert notestore.read_bytes() == before


async def test_search_finds_a_note(tools, notestore):
    await _sync(tools, notestore)
    hits = await tools.db.search_fts("Lechuguilla permit")
    assert hits and hits[0].metadata["title"] == "Caving"


# ── When it can't read ───────────────────────────────────────────────────────


async def test_missing_database_is_an_error_without_its_path(tools, tmp_path):
    result = await _sync(tools, tmp_path / "nowhere" / "NoteStore.sqlite")
    assert result["synced"] == 0
    assert "No Apple Notes database found" in result["error"]
    assert str(tmp_path) not in result["error"]


async def test_something_else_is_an_error(tools, tmp_path):
    other = tmp_path / "NoteStore.sqlite"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
    result = await _sync(tools, other)
    assert "Can't open the Apple Notes database" in result["error"]


def test_older_schemas_without_optional_columns(tmp_path):
    db = tmp_path / "NoteStore.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT,
            ZNAME TEXT, ZTITLE1 TEXT, ZTITLE2 TEXT, ZOWNER INTEGER, ZFOLDER INTEGER,
            ZCREATIONDATE1 TIMESTAMP, ZMODIFICATIONDATE1 TIMESTAMP);
        CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB);
        """
    )
    conn.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES (1, 'a', 'iCloud', NULL, NULL, NULL, NULL, NULL, NULL)")
    conn.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES (2, 'f', NULL, NULL, 'Notes', 1, NULL, NULL, NULL)")
    conn.execute(f"INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES (3, 'n', NULL, 'Hi', NULL, NULL, 2, {T0}, {T0})")
    conn.execute("INSERT INTO ZICNOTEDATA VALUES (1, 3, ?)", (zdata("Hi\nthere"),))
    conn.commit()
    conn.close()
    with NoteStoreReader(db) as reader:
        [note] = reader.notes()
        assert note.folder == "iCloud/Notes" and not note.locked and not note.deleted
        assert reader.body(note) == "Hi\nthere"


# ── Wiring ───────────────────────────────────────────────────────────────────


def test_configured_wherever_a_path_is_set():
    from memoreei.config import Config

    assert "notes" in Config(notes_db_path="/x/NoteStore.sqlite").configured_connectors()
    assert "notes" not in Config().configured_connectors()


async def test_sync_manager_runs_it(tools, notestore, monkeypatch):
    from memoreei.config import Config
    from memoreei.sync_manager import SyncManager

    monkeypatch.setenv("NOTES_DB_PATH", str(notestore))
    monkeypatch.setattr("memoreei.config.get_config", lambda: Config(notes_db_path=str(notestore)))
    result = await SyncManager().sync_everything(tools)
    assert result["connectors"]["notes"] == 4  # parts stored, no error
    assert len(await _stored(tools)) == 4


def test_not_on_the_network_surface():
    from memoreei.server import LOCAL_TOOLS, NETWORK_TOOLS

    assert "sync_notes" in {fn.__name__ for fn in LOCAL_TOOLS}
    assert "sync_notes" not in {fn.__name__ for fn in NETWORK_TOOLS}
