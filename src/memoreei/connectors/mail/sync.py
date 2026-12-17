"""Email accounts, into memory: new mail stored, mail the app no longer has marked.

Each account's mail is read by its kind's reader (Apple Mail's files, or IMAP with an
App Password) and
stored one thread per source, ``email:<address>:<thread>``, so get_context returns the
thread. A message the mail app keeps twice (in two mailboxes) is stored once.
"""
from __future__ import annotations

import asyncio
import hashlib
import sys
import time
from pathlib import Path
from typing import Any, Iterator

from ulid import ULID

from memoreei import attachments, marks
from memoreei.attachments import store as attachments_store
from memoreei.attachments.sources import mail_attachments
from memoreei.attachments.store import Attachment
from memoreei.connectors.mail import accounts as store
from memoreei.connectors.mail import apple_mail, imap
from memoreei.connectors.mail.accounts import SOURCE_PREFIX, Account
from memoreei.connectors.mail.apple_mail import MailUnavailable
from memoreei.connectors.mail.message import ParsedMail, parse, thread_subject
from memoreei.storage.database import Database
from memoreei.storage.models import MemoryItem

BATCH_SIZE = 100


def thread_key(parsed: ParsedMail, info: dict[str, Any]) -> str:
    """The mail app's own thread id when it has one (Apple Mail's conversation-id),
    else the root of the message's References."""
    conversation = info.get("conversation-id")
    if isinstance(conversation, int) and conversation:
        return str(conversation)
    return "r" + hashlib.sha1(parsed.thread_root.encode()).hexdigest()[:16]


def to_memory_item(account: Account, parsed: ParsedMail, info: dict[str, Any],
                   mailbox: str) -> MemoryItem:
    source = f"{SOURCE_PREFIX}:{account.address}:{thread_key(parsed, info)}"
    sender = parsed.from_name or parsed.from_addr or "unknown"
    lines = [f"Subject: {parsed.subject or '(no subject)'}",
             f"From: {sender}" + (f" <{parsed.from_addr}>" if parsed.from_addr else "")]
    if parsed.to:
        lines.append("To: " + ", ".join(parsed.to))
    if parsed.cc:
        lines.append("Cc: " + ", ".join(parsed.cc))
    content = "\n".join(lines) + "\n\n" + parsed.body
    if parsed.attachments:
        content += "\n[Attachments: " + ", ".join(a["name"] for a in parsed.attachments) + "]"
    ts = parsed.ts
    if ts is None:
        received = info.get("date-received")
        ts = int(received) if isinstance(received, (int, float)) else int(time.time())
    others = [a for a in parsed.addresses if a != account.address]
    metadata: dict[str, Any] = {
        "account": account.address,
        "message_id": parsed.message_id,
        "subject": parsed.subject,
        "from": parsed.from_addr,
        # sender_phone holds a sender's identifier for search's participant filter and for
        # naming people from contacts: a phone number elsewhere, an address here.
        "sender_phone": parsed.from_addr,
        "to": parsed.to,
        "cc": parsed.cc,
        "is_from_me": parsed.from_addr == account.address,
        "is_group": len(others) > 1,
        "chat_name": thread_subject(parsed.subject),
        "mailbox": mailbox,
        "mail_app": account.kind,
    }
    if parsed.bulk:
        metadata["bulk"] = True
    if parsed.attachments:
        metadata["attachments"] = parsed.attachments
    if info.get("remote-id") is not None:
        metadata["remote_id"] = str(info["remote-id"])
    return MemoryItem(
        id=str(ULID()), source=source, source_id=f"{source}:{parsed.message_id}",
        content=content.strip(), summary=parsed.subject or None, participants=[sender],
        ts=ts, ingested_at=int(time.time()), metadata=metadata, embedding=None,
    )


def _read_batch(account_dir: Path, files: list[tuple[str, Path]],
                keep_files: bool = False) -> list[tuple[str, ParsedMail | None, dict, str]]:
    """Parse a batch of files (in a thread: it's disk and CPU)."""
    out = []
    for rel, path in files:
        try:
            raw, info = apple_mail.read_emlx(path)
            parsed = parse(raw, keep_files)
        except (OSError, ValueError):
            parsed, info = None, {}
        out.append((rel, parsed, info, apple_mail.mailbox_name(str(Path(rel).parent))))
    return out


def _attachments_of(item: MemoryItem, parsed: ParsedMail, emlx: Path | None = None) -> list[Attachment]:
    """A message's attachments, to queue (memoreei.attachments), in its thread."""
    if not parsed.attachments:
        return []
    meta = {k: item.metadata[k] for k in ("account", "subject", "from", "sender_phone", "is_from_me",
                                          "is_group", "chat_name", "mailbox") if k in item.metadata}
    return mail_attachments(parsed, item.source, item.source_id or "", item.participants[0],
                            item.ts, meta, emlx)


# The accounts being read right now, by id: how many new messages are stored so far and
# how many files have been looked at, for the dashboard's Email page. This process only.
PROGRESS: dict[int, dict[str, int]] = {}


def _next_new(files: Iterator[tuple[str, Path]], seen: dict[str, str], current: set[str],
              size: int) -> list[tuple[str, Path]]:
    """Walk on until *size* files not read before turn up (or the walk ends), noting every
    file passed in *current*. Runs in a thread: it's the disk."""
    chunk: list[tuple[str, Path]] = []
    for rel, path in files:
        current.add(rel)
        if rel not in seen:
            chunk.append((rel, path))
            if len(chunk) >= size:
                break
    return chunk


async def sync_account(db: Database, embedder: Any, account: Account,
                       home: Path | None = None) -> dict[str, int]:
    """Read an account's new mail files and settle the ones that went. Raises
    MailUnavailable when the mail app's files can't be read.

    New files are stored a batch at a time as the walk finds them, so mail starts
    arriving at once rather than after minutes of walking a big mailbox; what went is
    settled once the walk is over.
    """
    if account.kind == "imap":
        return await _sync_imap(db, embedder, account)
    if account.kind != "apple_mail":
        raise MailUnavailable(f"memoreei can't read {account.kind!r} accounts yet.")
    store_path = await asyncio.to_thread(apple_mail.store_dir, home)
    account_dir = store_path / account.location if store_path else None
    if account_dir is None or not account_dir.is_dir():
        raise MailUnavailable(f"Apple Mail no longer has {account.address} on this computer. "
                              "Add it in Mail again, or remove it from memoreei.")
    seen = await store.seen_files(db, account.id)
    held = await store.held_messages(db, account)
    counts = {"synced": 0, "skipped_bulk": 0, "duplicates": 0, "marked": 0, "removed": 0}
    present: set[str] = set()
    current: set[str] = set()
    known = set(held)
    files = apple_mail.iter_mail_files(account_dir, account.include_drafts)
    progress = PROGRESS[account.id] = {"stored": 0, "looked": 0}

    from tqdm import tqdm

    try:
        # No addresses or subjects in the bar: stderr is the app's log.
        with tqdm(desc="  Mail", unit="msg", file=sys.stderr, disable=None) as bar:
            while chunk := await asyncio.to_thread(_next_new, files, seen, current, BATCH_SIZE):
                keep_files = attachments.enabled(SOURCE_PREFIX)
                read = await asyncio.to_thread(_read_batch, account_dir, chunk, keep_files)
                items: list[MemoryItem] = []
                to_queue: list[Attachment] = []
                seen_now: list[tuple[str, str]] = []
                for rel, parsed, info, mailbox in read:
                    if parsed is None:
                        seen_now.append((rel, ""))
                        continue
                    seen_now.append((rel, parsed.message_id))
                    present.add(parsed.message_id)
                    item = to_memory_item(account, parsed, info, mailbox)
                    if parsed.message_id in known:
                        counts["duplicates"] += 1
                        if keep_files:  # stored before attachments were on: theirs now
                            to_queue += _attachments_of(item, parsed, account_dir / rel)
                        continue
                    if parsed.bulk and not account.index_bulk:
                        counts["skipped_bulk"] += 1
                        continue
                    known.add(parsed.message_id)
                    if keep_files:
                        to_queue += _attachments_of(item, parsed, account_dir / rel)
                    items.append(item)
                if items:
                    embeddings = await embedder.embed([i.content for i in items])
                    for item, emb in zip(items, embeddings):
                        item.embedding = emb
                    await db.bulk_insert(items)
                    counts["synced"] += len(items)
                if to_queue:
                    await attachments_store.queue(db, to_queue)
                # After each batch, so a stop resumes here rather than from the start.
                await store.mark_seen(db, account.id, seen_now)
                progress["stored"] = counts["synced"]
                progress["looked"] = len(current)
                bar.update(len(chunk))
    finally:
        PROGRESS.pop(account.id, None)

    present |= {seen[f] for f in seen if f in current}
    vanished = [f for f in seen if f not in current]
    if vanished:
        counts.update(await _settle_gone(db, account, [seen[f] for f in vanished], present, held))
        await store.forget_files(db, account.id, vanished)
    return counts


def _imap_password(account: Account) -> str:
    from memoreei.config import get_config
    from memoreei.storage import vault

    password = vault.read_secrets(get_config().db_path).get(imap.secret_name(account.id))
    if not password:
        raise MailUnavailable(f"There's no App Password for {account.address}. Remove the account "
                              "and add it again with one.")
    return password


def _parse_fetched(fetched: list[imap.Fetched],
                   keep_files: bool = False) -> list[tuple[imap.Fetched, ParsedMail | None]]:
    out = []
    for f in fetched:
        try:
            out.append((f, parse(f.raw, keep_files)))
        except (ValueError, LookupError):
            out.append((f, None))
    return out


async def _sync_imap(db: Database, embedder: Any, account: Account) -> dict[str, int]:
    """New mail over IMAP, newest first, a batch at a time; then what left All Mail."""
    password = await asyncio.to_thread(_imap_password, account)
    session = await asyncio.to_thread(imap.Session, imap.host_of(account.location), account.address, password)
    counts = {"synced": 0, "skipped_bulk": 0, "duplicates": 0, "marked": 0, "removed": 0}
    progress = PROGRESS[account.id] = {"stored": 0, "looked": 0}
    try:
        mailbox = await asyncio.to_thread(session.mailbox)
        validity, uids = await asyncio.to_thread(session.uids, mailbox)
        seen = await store.seen_files(db, account.id)
        held = await store.held_messages(db, account)
        known = set(held)
        present: set[str] = set()
        current = {f"{validity}/{u}" for u in uids}
        new = sorted((u for u in uids if f"{validity}/{u}" not in seen), reverse=True)
        progress["looked"] = len(current) - len(new)
        mailbox_name = "All Mail" if mailbox != "INBOX" else "INBOX"
        for start in range(0, len(new), imap.FETCH_BATCH):
            batch = new[start:start + imap.FETCH_BATCH]
            fetched = await asyncio.to_thread(session.fetch, batch)
            keep_files = attachments.enabled(SOURCE_PREFIX)
            parsed_all = await asyncio.to_thread(_parse_fetched, fetched, keep_files)
            items: list[MemoryItem] = []
            to_queue: list[Attachment] = []
            seen_now: list[tuple[str, str]] = []
            for f, parsed in parsed_all:
                key = f"{validity}/{f.uid}"
                if parsed is None:
                    seen_now.append((key, ""))
                    continue
                seen_now.append((key, parsed.message_id))
                if "\\Draft" in f.labels and not account.include_drafts:
                    continue  # looked at, not kept; read again if drafts are turned on
                present.add(parsed.message_id)
                info = {"conversation-id": f.thread, "remote-id": f.uid, "date-received": f.received}
                item = to_memory_item(account, parsed, info, mailbox_name)
                if parsed.message_id in known:
                    counts["duplicates"] += 1
                    if keep_files:  # stored before attachments were on: theirs now
                        to_queue += _attachments_of(item, parsed)
                    continue
                if parsed.bulk and not account.index_bulk:
                    counts["skipped_bulk"] += 1
                    continue
                known.add(parsed.message_id)
                if keep_files:
                    to_queue += _attachments_of(item, parsed)
                if f.labels:
                    item.metadata["labels"] = [lb for lb in f.labels if lb not in ("\\Draft",)]
                items.append(item)
            if items:
                embeddings = await embedder.embed([i.content for i in items])
                for item, emb in zip(items, embeddings):
                    item.embedding = emb
                await db.bulk_insert(items)
                counts["synced"] += len(items)
            if to_queue:
                await attachments_store.queue(db, to_queue)
            await store.mark_seen(db, account.id, seen_now)
            progress["stored"] = counts["synced"]
            progress["looked"] += len(batch)
    finally:
        PROGRESS.pop(account.id, None)
        await asyncio.to_thread(session.close)

    present |= {seen[f] for f in seen if f in current}
    vanished = [f for f in seen if f not in current]
    if vanished:
        counts.update(await _settle_gone(db, account, [seen[f] for f in vanished], present, held))
        await store.forget_files(db, account.id, vanished)
    return counts


async def _settle_gone(db: Database, account: Account, vanished_ids: list[str],
                       present: set[str], held: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Mark (or, mirroring, delete) messages whose every file the mail app has removed."""
    gone = sorted({m for m in vanished_ids
                   if m and m not in present and m in held and not held[m]["gone"]})
    if not gone:
        return {}
    if marks.too_many(len(gone), len(held)):
        print(f"memoreei: Mail: {len(gone)} of {len(held)} messages are missing at once; "
              "not marking them (a different or emptied mailbox?)", file=sys.stderr)
        return {}
    prefix = f"{SOURCE_PREFIX}:{account.address}"
    if marks.mirrors(SOURCE_PREFIX):
        return {"removed": await db.delete_own(prefix, gone)}
    return {"marked": await db.mark_gone(prefix, gone, how="deleted")}


async def sync_mail(db: Database, embedder: Any, home: Path | None = None) -> dict[str, Any]:
    """Sync every email account. Never raises: an account's error is in its entry."""
    results: dict[str, Any] = {}
    total = 0
    for account in await store.list_accounts(db):
        try:
            counts = await sync_account(db, embedder, account, home)
        except MailUnavailable as exc:
            await store.update_account(db, account.id, last_error=str(exc))
            results[account.name] = {"error": str(exc)}
            continue
        except Exception as exc:  # one account's trouble mustn't stop the others
            await store.update_account(db, account.id, last_error=str(exc))
            results[account.name] = {"error": str(exc)}
            continue
        await store.update_account(db, account.id, last_synced_at=int(time.time()), last_error=None)
        results[account.name] = counts
        total += counts["synced"]
    out: dict[str, Any] = {"synced": total, "accounts": results}
    errors = [f"{name}: {r['error']}" for name, r in results.items() if "error" in r]
    if errors:
        out["error"] = "; ".join(errors)
    return out


async def delete_bulk(db: Database, account: Account) -> int:
    """Delete an account's stored bulk mail: what turning bulk off means for what was kept.
    Its files are read again if bulk is turned back on (see accounts.forget_seen)."""
    held = await store.held_messages(db, account)
    ids = [m for m, h in held.items() if h["bulk"]]
    return await db.delete_own(f"{SOURCE_PREFIX}:{account.address}", ids) if ids else 0


async def change_account(db: Database, account: Account, *, label: str | None = None,
                         index_bulk: bool | None = None, include_drafts: bool | None = None) -> dict[str, Any]:
    """Change what's stored from an account, as `memoreei mail set` and the dashboard do.

    None leaves a setting as it is; a label of '' goes back to the address. Turning bulk
    off deletes the bulk mail already kept; turning bulk or drafts on reads the account's
    files again at the next sync (nothing is stored twice). Returns what changed, and
    under "deleted" how many bulk messages went.
    """
    changes: dict[str, Any] = {}
    if label is not None and (label or None) != account.label:
        changes["label"] = label or None
    if index_bulk is not None and index_bulk != account.index_bulk:
        changes["index_bulk"] = int(index_bulk)
    if include_drafts is not None and include_drafts != account.include_drafts:
        changes["include_drafts"] = int(include_drafts)
    deleted = await delete_bulk(db, account) if changes.get("index_bulk") == 0 else 0
    if changes:
        await store.update_account(db, account.id, **changes)
    if changes.get("index_bulk") == 1 or changes.get("include_drafts") == 1:
        await store.forget_seen(db, account.id)
    return {**changes, "deleted": deleted}


async def bulk_held(db: Database, account: Account) -> int:
    """How many bulk messages are kept from an account: what turning bulk off deletes."""
    return sum(1 for h in (await store.held_messages(db, account)).values() if h["bulk"])


async def add_imap_account(db: Database, address: str, password: str, label: str | None = None,
                           host: str = imap.GMAIL_HOST) -> Account:
    """Sign in once to prove the App Password works, then keep the account and its
    password (in the vault, by the account's id). Raises MailUnavailable saying what to
    do when the sign-in fails, and keeps nothing then."""
    from memoreei.config import get_config
    from memoreei.storage import vault

    address = address.strip().lower()
    if "@" not in address:
        raise MailUnavailable(f"{address!r} isn't an email address.")
    password = imap.clean_password(password)
    if not password:
        raise MailUnavailable("Enter the account's App Password.")
    await asyncio.to_thread(imap.check, address, password, host)
    account = await store.add_account(db, "imap", address, imap.location_for(address, host), label or None)
    await asyncio.to_thread(vault.write_secrets, get_config().db_path, {imap.secret_name(account.id): password})
    return account


async def forget_imap_password(account: Account) -> None:
    """With its account: the App Password is only for reading that account."""
    from memoreei.config import get_config
    from memoreei.storage import vault

    if account.kind == "imap":
        await asyncio.to_thread(vault.write_secrets, get_config().db_path, {imap.secret_name(account.id): ""})
