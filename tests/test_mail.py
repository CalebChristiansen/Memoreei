"""Email accounts read from Apple Mail's files: a made-up store, made-up mail."""
from __future__ import annotations

import plistlib
import sqlite3
from pathlib import Path

import pytest

from memoreei.connectors.mail import accounts as store
from memoreei.connectors.mail import apple_mail
from memoreei.connectors.mail.message import cut_quoted, parse, thread_subject
from memoreei.connectors.mail.sync import delete_bulk, sync_mail
from memoreei.storage.database import Database
from memoreei.tools.memory_tools import MemoryTools

OWNER = "zezima@example.com"
FRIEND = "Hans <hans@example.com>"
UUID = "0A1B2C3D-0000-4000-8000-00000000ABCD"
LOCAL = "11111111-2222-4333-8444-555555555555"  # "On My Mac": no address


class WordEmbedder:
    VOCAB = ["pizza", "lunch", "coupon", "invoice", "concert", "garden"]

    def _embed(self, text: str) -> list[float]:
        return [1.0 if w in text.lower() else 0.0 for w in self.VOCAB]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def mail(subject: str, body: str, *, frm: str = FRIEND, to: str = OWNER, mid: str | None,
         extra: str = "", date: str = "Tue, 03 Mar 2026 09:14:00 +0000",
         ctype: str = "text/plain") -> bytes:
    head = f"From: {frm}\nTo: {to}\nSubject: {subject}\nDate: {date}\n"
    if mid:
        head += f"Message-ID: {mid}\n"
    return (head + extra + f"Content-Type: {ctype}; charset=utf-8\n\n{body}\n").encode()


ATTACHED = (b"From: Hans <hans@example.com>\nTo: zezima@example.com\nSubject: Invoice\n"
            b"Date: Wed, 04 Mar 2026 10:00:00 +0000\nMessage-ID: <m7@example.com>\n"
            b"MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=XX\n\n"
            b"--XX\nContent-Type: text/plain\n\nThe invoice is attached.\n"
            b"--XX\nContent-Type: application/pdf\nContent-Disposition: attachment; filename=\"invoice.pdf\"\n"
            b"Content-Transfer-Encoding: base64\n\nJVBERi0xLjQK\n--XX--\n")


def write_emlx(path: Path, raw: bytes, **info) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"{len(raw)}\n".encode() + raw + plistlib.dumps(info))


def make_store(home: Path) -> Path:
    """A Mail store with one Gmail account and an "On My Mac", and an accounts database."""
    v = home / "Library" / "Mail" / "V9"
    (v / "MailData").mkdir(parents=True)
    acct = v / UUID
    all_mail = acct / "[Gmail].mbox" / "All Mail.mbox" / "G" / "Data" / "1" / "Messages"
    inbox = acct / "INBOX.mbox" / "G" / "Data" / "Messages"
    write_emlx(all_mail / "101.emlx", mail("Lunch plans", "Pizza on Friday?", mid="<m1@example.com>"),
               **{"conversation-id": 7, "remote-id": 101})
    write_emlx(all_mail / "102.emlx", mail(
        "Re: Lunch plans", "Yes, pizza works.\n\nOn Tue, 3 Mar 2026 at 09:14, Hans wrote:\n> Pizza on Friday?",
        frm=f"Zezima <{OWNER}>", to=FRIEND, mid="<m2@example.com>",
        extra="In-Reply-To: <m1@example.com>\nReferences: <m1@example.com>\n",
        date="Tue, 03 Mar 2026 10:00:00 +0000"), **{"conversation-id": 7})
    write_emlx(all_mail / "103.emlx", mail("Big sale", "Coupon inside, pizza half price", mid="<m3@example.com>",
                                           frm="Grand Exchange <news@example.com>",
                                           extra="List-Unsubscribe: <mailto:unsubscribe@example.com>\n"),
               **{"conversation-id": 9})
    write_emlx(all_mail / "107.partial.emlx", ATTACHED, **{"conversation-id": 11})
    write_emlx(all_mail / "108.emlx", mail("Concert", "<p>Tickets for the <b>concert</b></p>",
                                           mid="<m8@example.com>", ctype="text/html"),
               **{"conversation-id": 12})
    write_emlx(inbox / "201.emlx", mail("Lunch plans", "Pizza on Friday?", mid="<m1@example.com>"),
               **{"conversation-id": 7})  # the same message, kept twice by Mail
    write_emlx(acct / "[Gmail].mbox" / "Spam.mbox" / "Messages" / "301.emlx",
               mail("You won", "garden prize", mid="<spam@example.com>"))
    write_emlx(acct / "[Gmail].mbox" / "Drafts.mbox" / "Messages" / "401.emlx",
               mail("Draft", "garden plans", frm=OWNER, to=FRIEND, mid="<d1@example.com>"))
    (v / LOCAL / "Notes.mbox").mkdir(parents=True)

    accounts = home / "Library" / "Accounts"
    accounts.mkdir(parents=True)
    con = sqlite3.connect(accounts / "Accounts4.sqlite")
    con.executescript("""
        CREATE TABLE ZACCOUNTTYPE (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT);
        CREATE TABLE ZACCOUNT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT, ZUSERNAME TEXT,
                               ZACCOUNTTYPE INTEGER, ZPARENTACCOUNT INTEGER);
        INSERT INTO ZACCOUNTTYPE VALUES (1, 'com.apple.account.Google'), (2, 'com.apple.account.IMAP'),
                                        (3, 'com.apple.account.OnMyDevice');
        INSERT INTO ZACCOUNT VALUES (1, 'PARENT', 'Zezima@Example.com', 1, NULL);
    """)
    con.execute("INSERT INTO ZACCOUNT VALUES (2, ?, NULL, 2, 1)", (UUID,))
    con.execute("INSERT INTO ZACCOUNT VALUES (3, ?, NULL, 3, NULL)", (LOCAL,))
    con.commit()
    con.close()
    return acct


@pytest.fixture
def home(tmp_path) -> Path:
    h = tmp_path / "home"
    make_store(h)
    return h


@pytest.fixture
async def db(tmp_path):
    d = Database(db_path=str(tmp_path / "mail.db"))
    await d.connect()
    yield d
    await d.close()


async def added(db: Database, **settings) -> store.Account:
    account = await store.add_account(db, "apple_mail", OWNER, UUID)
    if settings:
        await store.update_account(db, account.id, **settings)
        account = await store.find_account(db, OWNER)
    return account


# --- one message ------------------------------------------------------------------------

def test_a_reply_keeps_only_what_it_says():
    assert cut_quoted("Yes.\n\nOn Tue, 3 Mar 2026, Hans wrote:\n> Pizza?") == "Yes."
    assert cut_quoted("Sounds good\n> old line\nThanks") == "Sounds good\nThanks"


def test_a_forward_keeps_what_it_forwards():
    text = "FYI\n\n---------- Forwarded message ---------\nFrom: Hans <hans@example.com>\nDate: Mon\n\nThe plan"
    assert "The plan" in cut_quoted(text)


def test_parse_reads_html_attachments_and_bulk():
    html = parse(mail("Concert", "<p>Tickets for the <b>concert</b></p>", mid="<h@example.com>", ctype="text/html"))
    assert html.body == "Tickets for the concert"
    attached = parse(ATTACHED)
    assert attached.attachments == [{"name": "invoice.pdf", "type": "application/pdf", "size": 9}]
    assert attached.body == "The invoice is attached."
    bulk = parse(mail("Sale", "x", mid="<b@example.com>", extra="List-Unsubscribe: <mailto:u@example.com>\n"))
    assert bulk.bulk and not attached.bulk


def test_a_message_without_an_id_gets_a_stable_one():
    raw = mail("No id", "hello", mid=None)
    assert parse(raw).message_id == parse(raw).message_id
    assert parse(raw).message_id.endswith("@memoreei.invalid>")


def test_thread_subject_drops_reply_prefixes():
    assert thread_subject("Re: Fwd: RE: Lunch plans") == "Lunch plans"
    assert thread_subject("") == "(no subject)"


# --- Apple Mail's store --------------------------------------------------------------

def test_found_accounts_names_each_by_its_address(home):
    found = apple_mail.found_accounts(home)
    assert [(f.location, f.address, f.provider) for f in found] == [(UUID, OWNER, "Gmail")]


def test_no_mail_app_means_no_accounts(tmp_path):
    assert apple_mail.found_accounts(tmp_path) == []


# --- syncing ---------------------------------------------------------------------------

async def test_sync_stores_each_message_once_by_thread(db, home):
    await added(db)
    out = await sync_mail(db, WordEmbedder(), home)
    assert out["synced"] == 5 and "error" not in out
    assert out["accounts"][OWNER]["duplicates"] == 1
    sources = await db.list_sources()
    assert sources[f"email:{OWNER}:7"] == 2
    assert not any("spam" in s or "d1@" in s for s in sources)

    tools = MemoryTools(db, WordEmbedder())
    hit = (await tools.search_memoreei("pizza works", weights={"bulk": 0}))["results"]
    reply = next(r for r in hit if "Yes, pizza works." in r["content"])
    assert reply["sender"] == "me" and reply["chat"] == "Lunch plans" and reply["platform"] == "email"
    assert "> Pizza on Friday?" not in reply["content"]
    thread = (await tools.get_context(reply["id"]))["messages"]
    assert [m["sender"] for m in thread] == ["Hans", "me"]

    again = await sync_mail(db, WordEmbedder(), home)
    assert again["synced"] == 0


async def test_bulk_mail_ranks_below_other_mail_by_default(db, home):
    await added(db)
    await sync_mail(db, WordEmbedder(), home)
    results = (await MemoryTools(db, WordEmbedder()).search_memoreei("pizza"))["results"]
    pizza = [r["content"] for r in results if "pizza" in r["content"].lower()]
    assert len(pizza) == 3 and "Coupon" in pizza[-1]


async def test_bulk_mail_can_be_left_out_and_brought_back(db, home):
    account = await added(db)
    await sync_mail(db, WordEmbedder(), home)
    assert await delete_bulk(db, account) == 1
    await store.update_account(db, account.id, index_bulk=0)
    await store.forget_seen(db, account.id)
    out = await sync_mail(db, WordEmbedder(), home)
    assert out["synced"] == 0 and out["accounts"][OWNER]["skipped_bulk"] == 1
    await store.update_account(db, account.id, index_bulk=1)
    await store.forget_seen(db, account.id)
    assert (await sync_mail(db, WordEmbedder(), home))["synced"] == 1  # only the bulk one, again


async def test_drafts_only_when_asked(db, home):
    await added(db, include_drafts=1)
    await sync_mail(db, WordEmbedder(), home)
    found =(await MemoryTools(db, WordEmbedder()).search_memoreei("garden"))["results"]
    assert any("garden plans" in r["content"] for r in found)
    assert not any("garden prize" in r["content"] for r in found)  # Spam never


async def test_mail_gone_from_the_app_is_marked(db, home):
    await added(db)
    await sync_mail(db, WordEmbedder(), home)
    next(home.rglob("108.emlx")).unlink()
    out = await sync_mail(db, WordEmbedder(), home)
    assert out["accounts"][OWNER]["marked"] == 1
    hit = (await MemoryTools(db, WordEmbedder()).search_memoreei("concert"))["results"][0]
    assert hit["mark"].startswith("deleted in the mail app")


async def test_a_file_renamed_by_mail_is_not_gone(db, home):
    await added(db)
    await sync_mail(db, WordEmbedder(), home)
    partial = next(home.rglob("107.partial.emlx"))
    partial.rename(partial.with_name("107.emlx"))  # Mail downloaded its attachment
    out = await sync_mail(db, WordEmbedder(), home)
    assert out["synced"] == 0 and out["accounts"][OWNER]["marked"] == 0


async def test_an_account_mail_no_longer_has_says_so(db, home):
    await added(db)
    import shutil
    shutil.rmtree(next(home.rglob(UUID)))
    out = await sync_mail(db, WordEmbedder(), home)
    assert "no longer has" in out["error"]
    assert (await store.find_account(db, OWNER)).last_error


async def test_removing_an_account_keeps_its_mail_unless_asked(db, home):
    account = await added(db)
    await sync_mail(db, WordEmbedder(), home)
    assert await store.remove_account(db, account) == 0
    assert await db.count_memories() == 5
    account = await added(db)
    assert await store.remove_account(db, account, delete_mail=True) == 5
    assert await db.count_memories() == 0


async def test_find_account_by_label(db):
    account = await added(db)
    await store.update_account(db, account.id, label="Personal")
    assert (await store.find_account(db, "personal")).address == OWNER


async def test_sync_everything_runs_mail_once_an_account_is_added(db, home, monkeypatch):
    from memoreei.sync_manager import SyncManager

    tools = MemoryTools(db, WordEmbedder())
    cfg = type("Cfg", (), {"configured_connectors": lambda self: []})()
    assert await SyncManager._sources(tools, cfg) == []
    await added(db)
    assert await SyncManager._sources(tools, cfg) == ["mail"]


async def test_mail_is_stored_while_the_walk_goes_on(db, home, monkeypatch):
    """A big mailbox's first batch is stored before the walk has finished."""
    from memoreei.connectors.mail import sync as mail_sync

    await added(db)
    monkeypatch.setattr(mail_sync, "BATCH_SIZE", 2)
    order: list[str] = []
    walk = apple_mail.iter_mail_files

    def watched(*args):
        for item in walk(*args):
            order.append("found")
            yield item
        order.append("walked")

    real_insert = db.bulk_insert

    async def insert(items):
        order.append("stored")
        return await real_insert(items)

    monkeypatch.setattr(apple_mail, "iter_mail_files", watched)
    monkeypatch.setattr(db, "bulk_insert", insert)
    out = await sync_mail(db, WordEmbedder(), home)
    assert out["synced"] == 5
    assert order.index("stored") < order.index("walked")
    assert mail_sync.PROGRESS == {}  # nothing left saying it's being read


def test_next_new_skips_what_was_read_and_notes_everything():
    from memoreei.connectors.mail.sync import _next_new

    files = iter([("a", Path("a")), ("b", Path("b")), ("c", Path("c")), ("d", Path("d"))])
    current: set[str] = set()
    assert [r for r, _ in _next_new(files, {"b": "<b@example.com>"}, current, 2)] == ["a", "c"]
    assert current == {"a", "b", "c"}
    assert [r for r, _ in _next_new(files, {}, current, 2)] == ["d"]
    assert _next_new(files, {}, current, 2) == [] and current == {"a", "b", "c", "d"}

