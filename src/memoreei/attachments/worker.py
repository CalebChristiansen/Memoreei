"""Reads queued attachments, newest first, in the background: keeps a copy, finds the
words, and stores them as memories beside the message they came with.

One worker per server. A sync kicks it once the sources are looked through; it runs until
nothing is left to read and then waits for the next kick. The slow parts (OCR, speech)
run in a thread, so search and sync carry on meanwhile.
"""
from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ulid import ULID

from memoreei.attachments import enabled_platforms, extract, max_bytes, store
from memoreei.attachments.store import AUDIO, DOCUMENT, IMAGE, OTHER, VIDEO, Attachment
from memoreei.storage.database import Database
from memoreei.storage.models import MemoryItem

PART_CHARS = 2000   # what the embedder reads whole, near enough
MAX_PARTS = 100

LABELS = {IMAGE: "Photo", VIDEO: "Video", AUDIO: "Audio", DOCUMENT: "Document", OTHER: "File"}


class Missing(Exception):
    """The file isn't where the app said (not downloaded, offloaded to iCloud, or gone)."""


def _load(att: Attachment) -> tuple[bytes | None, Path | None]:
    """The attachment's bytes, or for a file too big to keep, its path. Blocks."""
    locator = att.locator
    if locator.get("signal_dir"):
        from memoreei.connectors.signal import files

        try:
            return files.read(Path(locator["signal_dir"]), locator["path"], locator.get("local_key"),
                              locator.get("size")), None
        except FileNotFoundError as exc:
            raise Missing("the file isn't on this computer") from exc
        except files.FileUnreadable as exc:
            raise extract.Unreadable(str(exc)) from exc
    if locator.get("path"):
        path = Path(locator["path"]).expanduser()
        try:
            size = path.stat().st_size
        except FileNotFoundError as exc:
            raise Missing("the file isn't on this computer (not downloaded, or kept in iCloud only)") from exc
        if size > max_bytes():
            return None, path
        return path.read_bytes(), None
    raise Missing("nowhere to read it from")


def memories_for(att: Attachment, text: str, how: str) -> list[MemoryItem]:
    """The memories an attachment's words become: a part each, in its message's chat."""
    label = str(att.meta.get("label") or "") if att.platform == "signal" else ""
    if not label.startswith("[") or label.startswith("[Document"):
        label = f"[{LABELS.get(att.kind, 'File')}" + (f": {att.name}]" if att.name else "]")
    parts = list(store.chunks(text, PART_CHARS))[:MAX_PARTS]
    now = int(time.time())
    items = []
    for i, part in enumerate(parts):
        where = f" (part {i + 1} of {len(parts)})" if len(parts) > 1 else ""
        meta = {k: v for k, v in att.meta.items() if k != "label"}
        meta["attachment"] = {"id": att.id, "name": att.name, "type": att.mime, "kind": att.kind,
                              "read_by": how, "part": i + 1, "parts": len(parts)}
        meta["message_source_id"] = att.message_id
        items.append(MemoryItem(
            id=str(ULID()), source=att.source,
            source_id=att.id if i == 0 else f"{att.id}#{i + 1}",
            content=f"{att.sender}: {label}{where}\n{part}", summary=None, participants=[att.sender],
            ts=att.ts, ingested_at=now, metadata=meta, embedding=None,
        ))
    return items


async def process(db: Database, embedder: Any, att: Attachment) -> str:
    """Read one attachment. Returns the state it ends in."""
    data = await store.read_data(db, att.id)
    path: Path | None = None
    if data is None:
        try:
            data, path = await asyncio.to_thread(_load, att)
        except Missing as exc:
            await store.finish(db, att.id, "failed", str(exc))
            return "failed"
        except extract.Unreadable as exc:
            await store.finish(db, att.id, "skipped", str(exc))
            return "skipped"
        except OSError as exc:
            await store.finish(db, att.id, "failed", f"couldn't read the file ({exc.strerror or exc})")
            return "failed"
        if data is not None:
            await store.keep(db, att.id, data)
    if att.kind == OTHER:
        await store.finish(db, att.id, "skipped", f"kept; memoreei doesn't read {att.mime or 'this kind of file'}")
        return "skipped"
    try:
        text, how = await asyncio.to_thread(extract.words, att.kind, att.mime, att.name, data, path)
    except extract.NotNow as exc:
        await store.finish(db, att.id, "failed", str(exc))
        return "failed"
    except extract.Unreadable as exc:
        await store.finish(db, att.id, "skipped", str(exc))
        return "skipped"
    except Exception as exc:  # a reader's own trouble: try again later, a few times
        await store.finish(db, att.id, "failed", f"{type(exc).__name__}: {exc}")
        return "failed"
    text = text.strip()
    items = memories_for(att, text, how) if text else []
    if items:
        embeddings = await embedder.embed([i.content for i in items])
        for item, emb in zip(items, embeddings):
            item.embedding = emb
        for item in items:
            await db.insert_new(item, commit=False)
        assert db._db is not None
        await db._db.commit()
    await store.finish(db, att.id, "done", how if text else f"{how}: no words found", len(text))
    return "done"


class Worker:
    """The background reader. kick() starts it if it isn't running."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self.again = False
        self.counts: dict[str, int] = {}
        self.current: str | None = None  # the kind being read now, for the dashboard

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def kick(self, tools: Any) -> None:
        """Start reading with *tools* (a MemoryTools: its db and embedder), or, if already
        reading, look again once done."""
        if self.running:
            self.again = True
            return
        self._task = asyncio.create_task(self._run(tools))
        self._task.add_done_callback(_report)

    async def _run(self, tools: Any) -> None:
        while True:
            self.again = False
            await run(tools.db, tools.embedder, counts=self.counts, on_item=self._now)
            if not self.again:
                break
        self.current = None

    def _now(self, att: Attachment | None) -> None:
        self.current = att.kind if att else None

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass


def _report(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        print(f"[attachments] Reading attachments stopped: {task.exception()!r}", file=sys.stderr)


async def run(db: Database, embedder: Any, limit: int | None = None,
              counts: dict[str, int] | None = None,
              on_item: Callable[[Attachment | None], None] | None = None) -> dict[str, int]:
    """Read what's queued from the sources attachments are on for, until none is left (or
    *limit* have been read). Returns how many ended in each state."""
    counts = counts if counts is not None else {}
    seen: set[str] = set()
    started = time.monotonic()
    while limit is None or sum(counts.values()) < limit:
        batch = [a for a in await store.to_do(db, enabled_platforms(), 10) if a.id not in seen]
        if not batch:
            break
        for att in batch:
            seen.add(att.id)
            if on_item:
                on_item(att)
            state = await process(db, embedder, att)
            counts[state] = counts.get(state, 0) + 1
            if limit is not None and sum(counts.values()) >= limit:
                break
    if on_item:
        on_item(None)
    if counts:
        took = int(time.monotonic() - started)
        print(f"[attachments] Read {counts.get('done', 0)} attachments in {took}s "
              f"({counts.get('failed', 0)} to try again later, {counts.get('skipped', 0)} with nothing to read)",
              file=sys.stderr)
    return counts


worker = Worker()
