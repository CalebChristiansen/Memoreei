"""Attachments (memoreei.attachments): the setting, the queue, the readers, and each source.

Everything is fake: chat.db, ChatStorage.sqlite and Signal's database are built here, OCR
and speech are stood in for, and documents are made by hand.
"""
from __future__ import annotations

import base64
import io
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest

from memoreei import attachments
from memoreei.attachments import extract, ocr, speech, store, worker
from memoreei.attachments.sources import scan
from memoreei.attachments.store import Attachment, attachment_id
from memoreei.config import reload_config
from memoreei.tools.memory_tools import MemoryTools, present


def _turn_on(home: Path, value: str = "all", **extra: str) -> None:
    lines = [f"{attachments.SETTING}={value}"] + [f"{k}={v}" for k, v in extra.items()]
    (home / "config.env").write_text("\n".join(lines) + "\n")
    reload_config()


@pytest.fixture
def tools(temp_db, mock_embedder) -> MemoryTools:
    return MemoryTools(db=temp_db, embedder=mock_embedder)


def _pdf(text: str) -> bytes:
    """A one-page PDF with *text* on it, made by hand."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % n + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


def _docx(*paragraphs: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')
    return out.getvalue()


# -- The setting -------------------------------------------------------------------------

def test_off_unless_asked(isolated_home):
    assert attachments.enabled_platforms() == []
    _turn_on(isolated_home, "imessage,email")
    assert attachments.enabled("imessage") and attachments.enabled("email")
    assert not attachments.enabled("signal")
    _turn_on(isolated_home, "all")
    assert attachments.enabled_platforms() == list(attachments.PLATFORMS)
    assert not attachments.enabled("discord")  # not a source attachments come from


def test_setting_for_one_and_all(isolated_home):
    _turn_on(isolated_home, "imessage")
    assert attachments.setting_for("signal", True) == "imessage,signal"
    assert attachments.setting_for("imessage", False) == ""
    assert attachments.setting_for(None, True) == "all"
    _turn_on(isolated_home, "all")
    assert attachments.setting_for("email", False) == "imessage,whatsapp,signal"


async def test_turning_mail_on_reads_mail_again(isolated_home, temp_db):
    from memoreei.connectors.mail.accounts import add_account, mark_seen, seen_files

    account = await add_account(temp_db, "apple_mail", "me@example.com", "UUID", None)
    await mark_seen(temp_db, account.id, [("INBOX.mbox/1.emlx", "<a@x>")])
    await attachments.set_enabled(temp_db, "imessage", True)
    assert await seen_files(temp_db, account.id)  # not mail: nothing to read again
    await attachments.set_enabled(temp_db, "email", True)
    assert await seen_files(temp_db, account.id) == {}
    assert "imessage,email" in (isolated_home / "config.env").read_text()


def test_size_limit(isolated_home):
    assert attachments.max_bytes() == 100 * 1024 * 1024
    _turn_on(isolated_home, "all", MEMOREEI_ATTACHMENTS_MAX_MB="0.5")
    assert attachments.max_bytes() == 512 * 1024


# -- The queue and the copies ------------------------------------------------------------

def _att(n: int = 1, **kw) -> Attachment:
    fields = dict(id=attachment_id("imessage:+1555:M1", n), platform="imessage", source="imessage:+1555",
                  message_id="imessage:+1555:M1", name="IMG_1.HEIC", mime="", ts=1_780_000_000,
                  sender="+1555", meta={"chat_name": "Zezima"})
    fields.update(kw)
    return Attachment(**fields)


def test_kinds_from_type_or_name():
    assert _att().mime == "image/heic" and _att().kind == "image"
    assert _att(name="clip.MOV").kind == "video"
    assert _att(name="Voice.m4a").kind == "audio"
    assert _att(name="rules.pdf").kind == "document"
    assert _att(name="x.bin", mime="application/octet-stream").kind == "other"
    assert _att(name=None, mime="text/plain").kind == "document"


async def test_queued_once_and_copies_kept_in_pieces(temp_db, monkeypatch):
    monkeypatch.setattr(store, "CHUNK", 10)
    data = b"0123456789" * 3 + b"xyz"
    assert await store.queue(temp_db, [_att(data=data)]) == 1
    assert await store.queue(temp_db, [_att(data=b"other")]) == 0
    assert await store.read_data(temp_db, _att().id) == data
    async with temp_db._db.execute("SELECT count(*) FROM attachment_data") as c:
        assert (await c.fetchone())[0] == 4
    stats = await store.stats(temp_db)
    assert stats["imessage"]["pending"] == 1 and stats["imessage"]["bytes"] == len(data)


def test_chunks_cut_at_paragraphs():
    text = ("word " * 50 + "\n\n") * 10
    parts = list(store.chunks(text, 600))
    assert all(len(p) <= 600 for p in parts)
    assert " ".join(parts).split() == text.split()


# -- Reading words -----------------------------------------------------------------------

def test_reads_a_pdf():
    assert "Grand Exchange prices" in extract.document("application/pdf", "prices.pdf", _pdf("Grand Exchange prices"))


def test_reads_word_documents():
    text = extract.document("", "rota.docx", _docx("Party rota", "Bring a hat"))
    assert text.splitlines()[:2] == ["Party rota", "Bring a hat"]


def test_reads_text_html_and_rtf():
    assert extract.document("text/plain", "a.txt", "café".encode()) == "café"
    assert extract.document("text/html", None, b"<p>Hello<script>x()</script></p><p>there</p>") == "Hello\nthere"
    assert "bold words" in extract.document("application/rtf", None, rb"{\rtf1 {\b bold} words\par}")


def test_unknown_files_are_unreadable():
    with pytest.raises(extract.Unreadable):
        extract.document("application/zip", "a.zip", b"PK")


def test_no_ocr_means_not_now(monkeypatch):
    ocr.engine_name.cache_clear()
    monkeypatch.setattr(ocr.sys, "platform", "linux")
    monkeypatch.setattr(ocr, "_tesseract", lambda: None)
    try:
        assert ocr.engine_name() == ""
        with pytest.raises(extract.NotNow):
            ocr.read_image(b"png")
    finally:
        ocr.engine_name.cache_clear()


def test_transcription_can_be_off(isolated_home):
    _turn_on(isolated_home, "all", MEMOREEI_TRANSCRIBE_MODEL="off")
    with pytest.raises(extract.Unreadable):
        speech.transcribe(b"", None)
    _turn_on(isolated_home, "all", MEMOREEI_TRANSCRIBE_MODEL="enormous")
    assert speech.model_name() == speech.DEFAULT_MODEL


@pytest.mark.skipif(not speech.installed(), reason="faster-whisper isn't installed")
def test_a_silent_video_has_no_words(tmp_path):
    """A real container through PyAV: a video with no sound track is nothing to hear,
    without the model being needed."""
    import av

    path = tmp_path / "silent.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.codec_context.width, stream.codec_context.height = 32, 32
        for _ in range(5):
            frame = av.VideoFrame(32, 32, "yuv420p")
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    assert speech.transcribe(None, path) == ""


def _tone(path: Path, seconds: float = 1.0, rate: int = 44100) -> Path:
    """A real AAC recording (.m4a, stereo, 44.1 kHz) of a 440 Hz tone, made with PyAV."""
    import av
    import numpy as np

    with av.open(str(path), "w") as out:
        stream = out.add_stream("aac", rate=rate)
        stream.codec_context.layout = "stereo"
        n = int(seconds * rate)
        wave = (0.5 * np.sin(2 * np.pi * 440 * np.arange(n) / rate)).astype(np.float32)
        for start in range(0, n, 1024):
            chunk = wave[start:start + 1024]
            frame = av.AudioFrame.from_ndarray(np.stack([chunk, chunk]).reshape(1, -1), format="flt",
                                               layout="stereo")
            frame.sample_rate = rate
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return path


@pytest.mark.skipif(not speech.installed(), reason="faster-whisper isn't installed")
def test_recordings_reach_whisper_as_16khz_mono(tmp_path, monkeypatch):
    """A real file through PyAV as installed (faster-whisper's own decoder broke on PyAV
    15+), to the model as the array Whisper wants. Only the model is stood in for."""
    import numpy as np

    path = _tone(tmp_path / "voice.m4a")
    heard: list = []

    class Model:
        def transcribe(self, audio, **kw):
            heard.append(audio)
            return iter([type("S", (), {"start": 65.0, "text": " meet me at the bank "})()]), None

    monkeypatch.setattr(speech, "_model", lambda name: Model())
    assert speech.transcribe(None, path) == "[1:05] meet me at the bank"
    assert speech.transcribe(path.read_bytes(), None) == "[1:05] meet me at the bank"
    audio = heard[0]
    assert isinstance(audio, np.ndarray) and audio.dtype == np.float32 and audio.ndim == 1
    assert abs(len(audio) - speech.SAMPLE_RATE) < 2048  # one second, give or take a frame
    assert 0.3 < float(np.abs(audio).max()) <= 1.0


@pytest.mark.skipif(not speech.installed(), reason="faster-whisper isn't installed")
async def test_a_model_failure_is_tried_again(tools, isolated_home, tmp_path, monkeypatch):
    _turn_on(isolated_home)
    path = _tone(tmp_path / "voice.m4a")

    def broken(name):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(speech, "_model", broken)
    await store.queue(tools.db, [_att(name="voice.m4a", locator={"path": str(path)})])
    assert await worker.run(tools.db, tools.embedder) == {"failed": 1}
    assert "model exploded" in (await store.get(tools.db, _att().id)).note


async def test_garbage_is_skipped_and_retry_revisits_recordings(tools, isolated_home, monkeypatch):
    if not speech.installed():
        pytest.skip("faster-whisper isn't installed")
    _turn_on(isolated_home)
    await store.queue(tools.db, [_att(name="voice.m4a", data=b"not a recording at all")])
    assert await worker.run(tools.db, tools.embedder) == {"skipped": 1}
    assert (await store.get(tools.db, _att().id)).note.startswith("the recording couldn't be opened")
    assert await store.retry_failed(tools.db) == 1
    assert (await store.get(tools.db, _att().id)).state == "pending"


# -- The worker ---------------------------------------------------------------------------

@pytest.fixture
def fake_readers(monkeypatch):
    monkeypatch.setattr(ocr, "read_image", lambda data: "WIFI: lumbridge-guest\npassword hunter2")
    monkeypatch.setattr(ocr, "engine_name", lambda: "vision")
    monkeypatch.setattr(speech, "transcribe", lambda data, path: "[0:01] meet me at the bank")
    monkeypatch.setattr(speech, "engine_name", lambda: "whisper-base")


async def _memories(db, prefix: str) -> list:
    async with db._db.execute("SELECT * FROM memories WHERE source_id LIKE ? ORDER BY source_id",
                              (prefix + "%",)) as c:
        from memoreei.storage.models import MemoryItem

        return [MemoryItem.from_row(dict(r)) for r in await c.fetchall()]


async def test_a_photos_words_join_its_chat(tools, isolated_home, tmp_path, fake_readers):
    _turn_on(isolated_home)
    photo = tmp_path / "IMG_1.HEIC"
    photo.write_bytes(b"heic bytes")
    await store.queue(tools.db, [_att(locator={"path": str(photo)})])
    assert (await worker.run(tools.db, tools.embedder)) == {"done": 1}
    [item] = await _memories(tools.db, _att().id)
    assert item.source == "imessage:+1555" and item.ts == 1_780_000_000
    assert item.content == "+1555: [Photo: IMG_1.HEIC]\nWIFI: lumbridge-guest\npassword hunter2"
    assert item.metadata["chat_name"] == "Zezima"
    assert item.metadata["attachment"]["read_by"] == "vision"
    assert await store.read_data(tools.db, _att().id) == b"heic bytes"  # the photo itself is kept
    shown = present(item, {})
    assert shown["attachment"]["name"] == "IMG_1.HEIC" and shown["chat"] == "Zezima"
    results = await tools.search_memoreei("hunter2")
    assert any("hunter2" in r["content"] for r in results["results"])


async def test_videos_are_transcribed(tools, isolated_home, tmp_path, fake_readers):
    _turn_on(isolated_home)
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"mov")
    await store.queue(tools.db, [_att(name="clip.mov", locator={"path": str(clip)})])
    await worker.run(tools.db, tools.embedder)
    [item] = await _memories(tools.db, _att().id)
    assert item.content == "+1555: [Video: clip.mov]\n[0:01] meet me at the bank"


async def test_a_long_document_is_cut_into_parts(tools, isolated_home, tmp_path, monkeypatch):
    _turn_on(isolated_home)
    monkeypatch.setattr(worker, "PART_CHARS", 100)
    doc = tmp_path / "book.txt"
    doc.write_text(("All work and no play. " * 10 + "\n\n") * 5)
    await store.queue(tools.db, [_att(name="book.txt", locator={"path": str(doc)})])
    await worker.run(tools.db, tools.embedder)
    items = await _memories(tools.db, _att().id)
    assert len(items) > 3
    assert items[0].source_id == _att().id
    assert "(part 1 of" in items[0].content


async def test_too_big_to_keep_is_still_read(tools, isolated_home, tmp_path):
    _turn_on(isolated_home, "all", MEMOREEI_ATTACHMENTS_MAX_MB="0.000001")
    doc = tmp_path / "notes.txt"
    doc.write_text("the treasure is under the bridge")
    await store.queue(tools.db, [_att(name="notes.txt", locator={"path": str(doc)})])
    await worker.run(tools.db, tools.embedder)
    assert "treasure" in (await _memories(tools.db, _att().id))[0].content
    assert await store.read_data(tools.db, _att().id) is None


async def test_a_missing_file_is_tried_again_later(tools, isolated_home, tmp_path):
    _turn_on(isolated_home)
    await store.queue(tools.db, [_att(locator={"path": str(tmp_path / "gone.jpg")})])
    assert await worker.run(tools.db, tools.embedder) == {"failed": 1}
    att = await store.get(tools.db, _att().id)
    assert att.state == "failed" and att.tries == 1 and "isn't on this computer" in att.note
    assert [a.id for a in await store.to_do(tools.db, ["imessage"])] == [att.id]


async def test_no_ocr_keeps_the_photo_and_waits(tools, isolated_home, tmp_path, monkeypatch):
    _turn_on(isolated_home)
    monkeypatch.setattr(ocr, "engine_name", lambda: "")
    await store.queue(tools.db, [_att(data=b"jpeg")])
    assert await worker.run(tools.db, tools.embedder) == {"failed": 1}
    assert await store.read_data(tools.db, _att().id) == b"jpeg"
    assert await store.retry_failed(tools.db) == 1


async def test_other_files_are_kept_not_read(tools, isolated_home):
    _turn_on(isolated_home)
    await store.queue(tools.db, [_att(name="game.zip", data=b"PK")])
    assert await worker.run(tools.db, tools.embedder) == {"skipped": 1}
    assert await store.read_data(tools.db, _att().id) == b"PK"


async def test_off_sources_wait(tools, isolated_home, tmp_path):
    _turn_on(isolated_home, "signal")
    await store.queue(tools.db, [_att(name="a.txt", data=b"hello")])
    assert await worker.run(tools.db, tools.embedder) == {}


# -- Marks and deletes follow the message --------------------------------------------------

async def test_attachment_words_follow_their_message(tools, isolated_home, tmp_path):
    from memoreei.storage.models import MemoryItem

    _turn_on(isolated_home)
    message = MemoryItem(id="01M", source="imessage:+1555", source_id="imessage:+1555:M1",
                         content="+1555: look", summary=None, participants=["+1555"], ts=1,
                         ingested_at=1, metadata={})
    await tools.db.insert_memory(message)
    await store.queue(tools.db, [_att(name="a.txt", data=b"secret plans")])
    await worker.run(tools.db, tools.embedder)
    # The attachment's words aren't a message the app could have deleted.
    assert set(await tools.db.own_message_ids("imessage")) == {"M1"}
    assert await tools.db.mark_gone("imessage", ["M1"], how="deleted") == 2
    assert await tools.db.delete_own("imessage", ["M1"]) == 2
    assert await store.get(tools.db, _att().id) is None
    assert await store.read_data(tools.db, _att().id) is None


# -- iMessage -------------------------------------------------------------------------------

def _chat_db(path: Path, files: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE handle (rowid INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE chat (rowid INTEGER PRIMARY KEY, chat_identifier TEXT, display_name TEXT, room_name TEXT);
        CREATE TABLE message (rowid INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
            is_from_me INTEGER, service TEXT, handle_id INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        CREATE TABLE attachment (rowid INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
            transfer_name TEXT, total_bytes INTEGER, hide_attachment INTEGER DEFAULT 0);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        INSERT INTO handle VALUES (1, '+15550001');
        INSERT INTO chat VALUES (1, '+15550001', NULL, NULL);
        INSERT INTO message VALUES (1, 'G1', char(65532), 800000000000000000, 0, 'iMessage', 1);
        INSERT INTO message VALUES (2, 'G2', 'here you go', 800000100000000000, 1, 'iMessage', 0);
        INSERT INTO chat_message_join VALUES (1, 1), (1, 2);
    """)
    (files / "IMG_1.jpeg").write_bytes(b"jpeg")
    (files / "rules.txt").write_text("no running in the bank")
    conn.executemany("INSERT INTO attachment VALUES (?, ?, ?, ?, ?, ?, ?)", [
        (1, "A1", str(files / "IMG_1.jpeg"), "image/jpeg", "IMG_1.jpeg", 4, 0),
        (2, "A2", str(files / "rules.txt"), "text/plain", "rules.txt", 22, 0),
        (3, "A3", str(files / "x.pluginPayloadAttachment"), None, "x.pluginPayloadAttachment", 1, 0),
        (4, "A4", str(files / "hidden.png"), "image/png", "hidden.png", 1, 1),
    ])
    conn.executemany("INSERT INTO message_attachment_join VALUES (?, ?)", [(1, 1), (2, 2), (2, 3), (2, 4)])
    conn.commit()
    conn.close()


async def test_imessage_history_is_queued_once(tools, isolated_home, tmp_path, monkeypatch, fake_readers):
    import memoreei.attachments.sources as sources_mod

    chat_db = tmp_path / "chat.db"
    _chat_db(chat_db, tmp_path)
    _turn_on(isolated_home, "imessage", IMESSAGE_DB_PATH=str(chat_db))
    monkeypatch.setattr(sources_mod.sys, "platform", "darwin")
    assert await scan(tools.db) == {"imessage": 2}
    assert await scan(tools.db) == {"imessage": 0}
    await worker.run(tools.db, tools.embedder)
    photo = await _memories(tools.db, "imessage:+15550001:G1:att:A1")
    rules = await _memories(tools.db, "imessage:+15550001:G2:att:A2")
    assert photo[0].content.startswith("+15550001: [Photo: IMG_1.jpeg]")
    assert rules[0].content == "me: [Document: rules.txt]\nno running in the bank"
    assert rules[0].metadata["is_from_me"] is True


# -- WhatsApp --------------------------------------------------------------------------------

async def test_whatsapp_media_is_queued(tools, isolated_home, tmp_path, monkeypatch):
    from tests.test_whatsapp import ZEZIMA, _make_chatstorage

    folder = tmp_path / "group.net.whatsapp.WhatsApp.shared"
    folder.mkdir()
    db = _make_chatstorage(folder)
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE ZWAMEDIAITEM ADD COLUMN ZMEDIALOCALPATH TEXT")
    conn.execute("ALTER TABLE ZWAMEDIAITEM ADD COLUMN ZFILESIZE INTEGER")
    conn.execute("UPDATE ZWAMEDIAITEM SET ZMEDIALOCALPATH = 'Media/" + ZEZIMA + "/a/sunset.jpg' WHERE Z_PK = 1")
    conn.execute("UPDATE ZWAMEDIAITEM SET ZMEDIALOCALPATH = 'Media/" + ZEZIMA + "/b/0b1c.pdf' WHERE Z_PK = 4")
    conn.commit()
    conn.close()
    for rel, data in ((f"Media/{ZEZIMA}/a/sunset.jpg", b"jpg"), (f"Media/{ZEZIMA}/b/0b1c.pdf", _pdf("Party rota"))):
        (folder / "Message" / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / "Message" / rel).write_bytes(data)
    _turn_on(isolated_home, "whatsapp", WHATSAPP_DB_PATH=str(db))
    monkeypatch.setattr(ocr, "engine_name", lambda: "")
    assert await scan(tools.db) == {"whatsapp": 2}
    await worker.run(tools.db, tools.embedder)
    [doc] = await _memories(tools.db, f"whatsapp:{ZEZIMA}:A7:att:")
    assert doc.content == "Zezima: [Document: party-rota.pdf]\nParty rota"
    assert (await store.get(tools.db, f"whatsapp:{ZEZIMA}:A3:att:1")).state == "failed"  # no OCR here


# -- Signal ---------------------------------------------------------------------------------

def test_signal_files_decrypt():
    from memoreei.connectors.signal import files

    key = base64.b64encode(os.urandom(64)).decode()
    sealed = files.encrypt(b"the photo", key, pad_to=64)
    assert files.decrypt(sealed, key, size=9) == b"the photo"
    with pytest.raises(files.FileUnreadable):
        files.decrypt(sealed[:-1] + b"\0", key, size=9)


async def test_signal_attachments_are_read_from_its_folder(tools, isolated_home, tmp_path, monkeypatch):
    from memoreei.connectors.signal import files
    from tests.test_signal import KEY, ZEZIMA, FakeSignal

    fake = FakeSignal(tmp_path / "Signal")
    monkeypatch.setenv("SIGNAL_DIR", str(fake.folder))
    for column in ("path TEXT", "localKey TEXT", "size INTEGER", "version INTEGER"):
        fake.conn.execute(f"ALTER TABLE message_attachments ADD COLUMN {column}")
    mid = fake.message("c-zez", sender=ZEZIMA, attachments=[
        {"contentType": "text/plain", "fileName": "trade.txt"},
        {"contentType": "audio/aac", "flags": 1, "duration": 3}])
    local_key = base64.b64encode(os.urandom(64)).decode()
    (fake.folder / "attachments.noindex" / "ab").mkdir(parents=True)
    (fake.folder / "attachments.noindex" / "ab" / "1").write_bytes(
        files.encrypt(b"200 lobsters for 1 party hat", local_key, pad_to=128))
    fake.conn.execute("UPDATE message_attachments SET path = 'ab/1', localKey = ?, size = 28, version = 2 "
                      "WHERE orderInMessage = 0", (local_key,))
    fake.conn.execute("UPDATE message_attachments SET path = 'ab/2', size = 3 WHERE orderInMessage = 1")
    fake.conn.commit()
    _turn_on(isolated_home, "signal", SIGNAL_DB_KEY=KEY)
    assert await scan(tools.db) == {"signal": 2}
    assert await scan(tools.db) == {"signal": 0}
    counts = await worker.run(tools.db, tools.embedder)
    assert counts == {"done": 1, "failed": 1}  # the voice note's file isn't there
    [item] = await _memories(tools.db, f"signal:c-zez:{mid}:att:0")
    assert item.content == "Zezima: [Document: trade.txt]\n200 lobsters for 1 party hat"
    fake.close()


# -- Mail -------------------------------------------------------------------------------------

def _mail_with_attachment() -> bytes:
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "Hans <hans@example.com>"
    msg["To"] = "me@example.com"
    msg["Subject"] = "Castle rota"
    msg["Message-ID"] = "<rota@example.com>"
    msg["Date"] = "Wed, 16 Dec 2026 10:00:00 +0000"
    msg.set_content("See attached.")
    msg.add_attachment(b"Monday: Hans walks the walls", maintype="text", subtype="plain", filename="rota.txt")
    return msg.as_bytes()


def test_mail_keeps_attachment_bytes_only_when_asked():
    from memoreei.connectors.mail.message import parse

    assert parse(_mail_with_attachment()).attachment_data == []
    parsed = parse(_mail_with_attachment(), keep_files=True)
    assert parsed.attachment_data == [b"Monday: Hans walks the walls"]
    assert parsed.attachments[0]["name"] == "rota.txt"


async def test_mail_attachments_are_queued_as_mail_is_read(tools, isolated_home, tmp_path, monkeypatch):
    from memoreei.connectors.mail import sync as mail_sync
    from memoreei.connectors.mail.accounts import add_account

    await add_account(tools.db, "imap", "me@example.com", "imap.gmail.com/me@example.com", None)

    class Session:
        def __init__(self, *a): pass
        def mailbox(self): return "[Gmail]/All Mail"
        def uids(self, mailbox): return 7, [1]
        def fetch(self, uids):
            from memoreei.connectors.mail.imap import Fetched
            return [Fetched(uid=1, raw=_mail_with_attachment(), thread=99, labels=[], received=1)]
        def close(self): pass

    monkeypatch.setattr(mail_sync.imap, "Session", Session)
    monkeypatch.setattr(mail_sync, "_imap_password", lambda a: "pw")
    await mail_sync.sync_mail(tools.db, tools.embedder)
    assert await store.stats(tools.db) == {}  # off: nothing queued
    await attachments.set_enabled(tools.db, "email", True)  # reads the account's mail again
    await mail_sync.sync_mail(tools.db, tools.embedder)
    await worker.run(tools.db, tools.embedder)
    [item] = await _memories(tools.db, "email:me@example.com:99:<rota@example.com>:att:")
    assert item.content == "Hans: [Document: rota.txt]\nMonday: Hans walks the walls"
    assert item.metadata["subject"] == "Castle rota"
    assert await store.read_data(tools.db, item.metadata["attachment"]["id"]) == b"Monday: Hans walks the walls"


# -- Words for sizes -------------------------------------------------------------------------

def test_sizes_in_words():
    from memoreei.attachments.status import size_words

    assert size_words(0) == "0 bytes" and size_words(1536) == "1.5 KB"
    assert size_words(3 * 1024 ** 3) == "3.0 GB"
