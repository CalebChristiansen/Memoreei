"""Apple Mail's files: the mail it has already downloaded, read where it keeps them.

Apple Mail signs in to Gmail (or iCloud, or anything) itself, with its own verified
client, and keeps each message as an ``.emlx`` file under ``~/Library/Mail/V<n>/<account
uuid>/<mailbox>.mbox/…``. An ``.emlx`` is a byte count, the raw message, and a plist
(``conversation-id``, ``remote-id``, ``date-received``…). A ``.partial.emlx`` is the same
with its attachments stored beside it; its text is still inside.

Which address an account folder belongs to is in ``~/Library/Accounts/Accounts4.sqlite``:
the folder's name is an account id there, whose parent account (a Google account, say)
has the address as its username.

Nothing here writes to Mail's files. Reading them needs Full Disk Access, which
Memoreei.app has for iMessage already.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

MAILBOX_SUFFIX = ".mbox"
# Never read: what the person threw away or marked as junk, and what hasn't been sent.
SKIPPED = {"spam", "junk", "junk e-mail", "junk email", "trash", "bin", "deleted messages",
           "deleted items", "outbox"}
DRAFTS = {"drafts"}
_UUID = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$", re.I)
_PROVIDERS = {"com.apple.account.Google": "Gmail", "com.apple.account.AppleAccount": "iCloud",
              "com.apple.account.Exchange": "Exchange", "com.apple.account.Yahoo": "Yahoo",
              "com.apple.account.AOL": "AOL", "com.apple.account.IMAP": "IMAP"}


class MailUnavailable(Exception):
    """Apple Mail's files can't be read, with what to do about it."""


@dataclass
class FoundAccount:
    location: str        # the account folder's name: Mail's id for the account
    address: str | None
    provider: str        # "Gmail", "iCloud", "IMAP", …


def mail_root(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "Mail"


def store_dir(home: Path | None = None) -> Path | None:
    """The newest ``V<n>`` folder of Apple Mail's, or None if Mail has never run here."""
    root = mail_root(home)
    try:
        versions = [p for p in root.iterdir() if re.fullmatch(r"V\d+", p.name) and p.is_dir()]
    except FileNotFoundError:
        return None
    except PermissionError as exc:
        raise MailUnavailable(_no_access(root)) from exc
    return max(versions, key=lambda p: int(p.name[1:]), default=None)


def _no_access(path: Path) -> str:
    return (f"Can't read {path}: memoreei needs Full Disk Access to read Apple Mail's "
            "files. Turn it on for Memoreei in System Settings → Privacy & Security → "
            "Full Disk Access.")


def _accounts_db(home: Path | None) -> Path:
    return (home or Path.home()) / "Library" / "Accounts" / "Accounts4.sqlite"


def _query_accounts(path: Path) -> dict[str, tuple[str | None, str]]:
    """Each account id: its address and provider."""
    sql = ("SELECT a.ZIDENTIFIER, coalesce(a.ZUSERNAME, p.ZUSERNAME), t.ZIDENTIFIER, pt.ZIDENTIFIER "
           "FROM ZACCOUNT a LEFT JOIN ZACCOUNTTYPE t ON a.ZACCOUNTTYPE = t.Z_PK "
           "LEFT JOIN ZACCOUNT p ON a.ZPARENTACCOUNT = p.Z_PK "
           "LEFT JOIN ZACCOUNTTYPE pt ON p.ZACCOUNTTYPE = pt.Z_PK")
    out: dict[str, tuple[str | None, str]] = {}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for ident, user, own_type, parent_type in con.execute(sql):
            provider = _PROVIDERS.get(parent_type or "", "") or _PROVIDERS.get(own_type or "", "Mail")
            address = user.lower() if user and "@" in user else None
            out[str(ident)] = (address, provider)
    finally:
        con.close()
    return out


def account_addresses(home: Path | None = None) -> dict[str, tuple[str | None, str]]:
    """Mail's account ids, each with its address and provider, from macOS's account list."""
    path = _accounts_db(home)
    if not path.exists():
        return {}
    try:
        return _query_accounts(path)
    except PermissionError as exc:
        raise MailUnavailable(_no_access(path.parent)) from exc
    except sqlite3.Error:
        # Locked or mid-write: read a copy instead.
        with tempfile.TemporaryDirectory() as tmp:
            for suffix in ("", "-wal", "-shm"):
                if Path(f"{path}{suffix}").exists():
                    shutil.copy2(f"{path}{suffix}", Path(tmp) / f"a.sqlite{suffix}")
            return _query_accounts(Path(tmp) / "a.sqlite")


def found_accounts(home: Path | None = None) -> list[FoundAccount]:
    """The accounts Apple Mail has on this computer. Quick: their folders and macOS's
    account list, never their files (a big mailbox took minutes to count)."""
    store = store_dir(home)
    if store is None:
        return []
    known = account_addresses(home)
    found = []
    for folder in sorted(store.iterdir()):
        if not (folder.is_dir() and _UUID.match(folder.name)):
            continue
        address, provider = known.get(folder.name, (None, "Mail"))
        if address is None:
            continue  # "On My Mac" and the like: no account to name it by
        found.append(FoundAccount(folder.name, address, provider))
    return found


def mailbox_name(relative_dir: str) -> str:
    """'[Gmail].mbox/All Mail.mbox/…' → '[Gmail]/All Mail'."""
    parts = [p[: -len(MAILBOX_SUFFIX)] for p in Path(relative_dir).parts if p.endswith(MAILBOX_SUFFIX)]
    return "/".join(parts)


def iter_mail_files(account_dir: Path, include_drafts: bool) -> Iterator[tuple[str, Path]]:
    """Each message file in an account's folder as the walk finds it: its path relative
    to the folder, and its path. Spam, Trash and the like are left out (Drafts too,
    unless asked). A big mailbox takes minutes to walk, so this hands files over as it
    goes rather than at the end."""
    skipped = SKIPPED if include_drafts else SKIPPED | DRAFTS
    try:
        for here, dirs, files in os.walk(account_dir, onerror=_raise):
            dirs[:] = [d for d in dirs if not (d.endswith(MAILBOX_SUFFIX)
                                               and d[: -len(MAILBOX_SUFFIX)].lower() in skipped)]
            rel_dir = Path(here).relative_to(account_dir).as_posix()
            for name in files:
                if name.endswith(".emlx"):
                    yield (name if rel_dir == "." else f"{rel_dir}/{name}"), Path(here) / name
    except PermissionError as exc:
        raise MailUnavailable(_no_access(account_dir)) from exc


def mail_files(account_dir: Path, include_drafts: bool) -> dict[str, Path]:
    """Every message file in an account's folder, by its path relative to the folder."""
    return dict(iter_mail_files(account_dir, include_drafts))


def _raise(exc: OSError) -> None:
    raise exc


def read_emlx(path: Path) -> tuple[bytes, dict[str, Any]]:
    """The raw message in an .emlx, and Mail's plist after it (empty if unreadable)."""
    data = path.read_bytes()
    newline = data.index(b"\n")
    size = int(data[:newline].strip())
    start = newline + 1
    raw = data[start:start + size]
    try:
        info = plistlib.loads(data[start + size:]) if data[start + size:].strip() else {}
    except Exception:
        info = {}
    return raw, info if isinstance(info, dict) else {}
