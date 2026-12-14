"""The email accounts memoreei reads, and the mail files it has read for each.

Rows live in the database (``mail_accounts``, ``mail_seen``); see storage.database.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from memoreei.storage.database import Database

SOURCE_PREFIX = "email"
# The mail app each kind of account is read from, as people call it.
APPS = {"apple_mail": "Apple Mail", "imap": "IMAP"}


@dataclass
class Account:
    id: int
    kind: str            # 'apple_mail' or 'imap'
    address: str
    label: str | None
    location: str        # apple_mail: the account's folder under ~/Library/Mail/V*/;
                         # imap: imap://<address>@<host>
    index_bulk: bool
    include_drafts: bool
    added_at: int
    last_synced_at: int | None
    last_error: str | None

    @property
    def name(self) -> str:
        return self.label or self.address

    @property
    def app(self) -> str:
        if self.kind == "imap":
            return "Gmail" if self.location.endswith("@imap.gmail.com") else "IMAP"
        return APPS.get(self.kind, self.kind)

    @property
    def source_prefix(self) -> str:
        """Every thread of this account is a source under this: 'email:<address>:'."""
        return f"{SOURCE_PREFIX}:{self.address}:"


def _conn(db: Database) -> Any:
    assert db._db is not None
    return db._db


def _account(row: Any) -> Account:
    return Account(id=row["id"], kind=row["kind"], address=row["address"], label=row["label"],
                   location=row["location"], index_bulk=bool(row["index_bulk"]),
                   include_drafts=bool(row["include_drafts"]), added_at=row["added_at"],
                   last_synced_at=row["last_synced_at"], last_error=row["last_error"])


async def list_accounts(db: Database) -> list[Account]:
    async with _conn(db).execute("SELECT * FROM mail_accounts ORDER BY id") as cursor:
        return [_account(r) for r in await cursor.fetchall()]


async def find_account(db: Database, which: str) -> Account | None:
    """An account by its address, its label or its id, as a person would type it."""
    which = which.strip()
    for account in await list_accounts(db):
        if which.lower() in (account.address.lower(), (account.label or "").lower(), str(account.id)):
            return account
    return None


async def add_account(db: Database, kind: str, address: str, location: str,
                      label: str | None = None) -> Account:
    conn = _conn(db)
    await conn.execute(
        "INSERT INTO mail_accounts (kind, address, label, location, added_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(kind, location) DO UPDATE SET address = excluded.address",
        (kind, address.lower(), label, location, int(time.time())))
    await conn.commit()
    async with conn.execute("SELECT * FROM mail_accounts WHERE kind = ? AND location = ?",
                            (kind, location)) as cursor:
        return _account(await cursor.fetchone())


async def update_account(db: Database, account_id: int, **changes: Any) -> None:
    allowed = {"label", "index_bulk", "include_drafts", "last_synced_at", "last_error"}
    if not changes or not set(changes) <= allowed:
        raise ValueError(f"Can't change {sorted(set(changes) - allowed)}")
    sets = ", ".join(f"{k} = ?" for k in changes)
    conn = _conn(db)
    await conn.execute(f"UPDATE mail_accounts SET {sets} WHERE id = ?", (*changes.values(), account_id))
    await conn.commit()


async def remove_account(db: Database, account: Account, delete_mail: bool = False) -> int:
    """Forget an account. Its mail stays searchable unless *delete_mail*; returns how many
    messages were deleted. Nothing is touched in the mail app."""
    conn = _conn(db)
    await conn.execute("DELETE FROM mail_seen WHERE account_id = ?", (account.id,))
    await conn.execute("DELETE FROM mail_accounts WHERE id = ?", (account.id,))
    await conn.commit()
    from memoreei.connectors.mail.sync import forget_imap_password

    await forget_imap_password(account)
    deleted = 0
    if delete_mail:
        for source in await db.list_sources():
            if source.startswith(account.source_prefix):
                deleted += await db.delete_by_source(source)
    return deleted


async def held_count(db: Database, account: Account) -> int:
    """How many messages are kept from an account: one indexed range, cheap enough to
    ask every few seconds while it's being read."""
    prefix = account.source_prefix
    async with _conn(db).execute(
        "SELECT count(*) FROM memories WHERE source >= ? AND source < ?",
        (prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)),
    ) as cursor:
        return (await cursor.fetchone())[0]


async def seen_files(db: Database, account_id: int) -> dict[str, str]:
    """Each file read for an account, and the message id it held ('' if none)."""
    async with _conn(db).execute("SELECT file, message_id FROM mail_seen WHERE account_id = ?",
                                 (account_id,)) as cursor:
        return {r[0]: r[1] for r in await cursor.fetchall()}


async def held_messages(db: Database, account: Account) -> dict[str, dict[str, Any]]:
    """The messages this memoreei stored itself from an account, by message id, each with
    whether it's bulk and whether it's marked gone."""
    prefix = account.source_prefix
    found: dict[str, dict[str, Any]] = {}
    async with _conn(db).execute(
        "SELECT source, source_id, coalesce(json_extract(metadata, '$.bulk'), 0), "
        "json_extract(metadata, '$.gone.how') IS NOT NULL FROM memories "
        f"WHERE substr(source, 1, ?) = ? AND source_id IS NOT NULL AND {db._OWN}",
        (len(prefix), prefix, db.memoreei_id),
    ) as cursor:
        for source, source_id, bulk, gone in await cursor.fetchall():
            if source_id.startswith(source + ":"):
                found[source_id[len(source) + 1:]] = {"bulk": bool(bulk), "gone": bool(gone)}
    return found


async def forget_files(db: Database, account_id: int, files: list[str]) -> None:
    if not files:
        return
    conn = _conn(db)
    await conn.executemany("DELETE FROM mail_seen WHERE account_id = ? AND file = ?",
                           [(account_id, f) for f in files])
    await conn.commit()


async def mark_seen(db: Database, account_id: int, files: list[tuple[str, str]]) -> None:
    """Record (file, message id) pairs as read."""
    if not files:
        return
    conn = _conn(db)
    await conn.executemany(
        "INSERT OR REPLACE INTO mail_seen (account_id, file, message_id) VALUES (?, ?, ?)",
        [(account_id, f, m) for f, m in files])
    await conn.commit()


async def forget_seen(db: Database, account_id: int) -> None:
    """Read every file again at the next sync (stored messages are not stored twice)."""
    conn = _conn(db)
    await conn.execute("DELETE FROM mail_seen WHERE account_id = ?", (account_id,))
    await conn.commit()
