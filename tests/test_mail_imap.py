"""Gmail read over IMAP with an App Password: a made-up server, made-up mail."""
from __future__ import annotations

import os

import pytest
from typer.testing import CliRunner

from memoreei.cli import app
from memoreei.config import get_config
from memoreei.connectors.mail import accounts as store
from memoreei.connectors.mail import add_imap_account, imap
from memoreei.connectors.mail.apple_mail import MailUnavailable
from memoreei.connectors.mail.sync import change_account, sync_mail
from memoreei.storage import vault
from memoreei.storage.database import Database
from tests.test_admin import ORIGIN, server, signed_in  # noqa: F401 - the fixture
from tests.test_mail import WordEmbedder, mail

ME = "zezima@gmail.com"
WORK = "zezima@work.example"
PASSWORD = "abcd efgh ijkl mnop"


class FakeGmail:
    """What imaplib would hand back, kept per account: {address: {uid: (raw, thrid, labels)}}."""

    boxes: dict[str, dict[int, tuple[bytes, int, list[str]]]] = {}
    validity = 7
    fetched: list[list[int]] = []

    def __init__(self, host: str, address: str, password: str) -> None:
        if imap.clean_password(password) != "abcdefghijklmnop":
            raise MailUnavailable(f"Google didn't accept the App Password for {address}.")
        self.address = address
        self.gmail = True

    def mailbox(self) -> str:
        return "[Gmail]/All Mail"

    def uids(self, mailbox: str) -> tuple[int, list[int]]:
        return self.validity, sorted(self.boxes.get(self.address, {}))

    def fetch(self, uids: list[int]) -> list[imap.Fetched]:
        self.fetched.append(list(uids))
        box = self.boxes[self.address]
        return [imap.Fetched(uid=u, raw=box[u][0], thread=box[u][1], labels=box[u][2], received=1772529240)
                for u in uids]

    def close(self) -> None:
        pass


@pytest.fixture
def gmail(monkeypatch):
    FakeGmail.boxes = {
        ME: {
            1: (mail("Pizza on Friday", "Pizza at Luigi's?", mid="<p1@x>"), 900, ["\\Inbox"]),
            2: (mail("Re: Pizza on Friday", "Yes, pizza.", frm=ME, to="hans@example.com", mid="<p2@x>"),
                900, ["\\Sent"]),
            3: (mail("Coupon", "50% off coupon", mid="<c1@x>", extra="List-Unsubscribe: <mailto:u@x>\n"),
                901, ["\\Inbox", "Promotions"]),
            4: (mail("Draft concert", "concert draft", frm=ME, mid="<d1@x>"), 902, ["\\Draft"]),
        },
        WORK: {1: (mail("Invoice", "The invoice for the garden", mid="<w1@x>"), 5, ["\\Inbox"])},
    }
    FakeGmail.fetched = []
    FakeGmail.validity = 7
    monkeypatch.setattr(imap, "Session", FakeGmail)
    monkeypatch.setattr(imap, "check", lambda address, password, host=imap.GMAIL_HOST:
                        FakeGmail(host, address, password).mailbox())
    return FakeGmail


async def _db() -> Database:
    db = Database(db_path=get_config().db_path)
    await db.connect()
    return db


# ── reading imaplib's answers ───────────────────────────────────────────────


def test_fetch_answers_are_parsed_whichever_order_gmail_sends_them():
    data = [
        (b'1 (X-GM-THRID 1790000000000000001 X-GM-LABELS ("\\\\Inbox" "My \\"Label\\"" Work) UID 41 '
         b'INTERNALDATE "03-Mar-2026 09:14:00 +0000" BODY[] {5}', b"hello"),
        b")",
        (b"2 (UID 42 BODY[] {3}", b"bye"),
        b' X-GM-THRID 7 X-GM-LABELS () INTERNALDATE "04-Mar-2026 10:00:00 +0000")',
    ]
    first, second = imap.parse_fetch(data)
    assert (first.uid, first.raw, first.thread) == (41, b"hello", 1790000000000000001)
    assert first.labels == ["\\Inbox", 'My "Label"', "Work"]
    assert first.received == 1772529240
    assert (second.uid, second.raw, second.thread, second.labels) == (42, b"bye", 7, [])


def test_app_passwords_lose_the_spaces_google_shows_them_with():
    assert imap.clean_password(" abcd efgh\tijkl mnop ") == "abcdefghijklmnop"
    assert imap.location_for("Zezima@Gmail.com") == "imap://zezima@gmail.com@imap.gmail.com"
    assert imap.host_of(imap.location_for(ME)) == "imap.gmail.com"


# ── several accounts ────────────────────────────────────────────────────────


async def test_two_gmail_accounts_each_with_their_own_password(gmail):
    db = await _db()
    try:
        me = await add_imap_account(db, ME, PASSWORD)
        work = await add_imap_account(db, WORK, PASSWORD, label="Work")
        assert (me.kind, me.app, work.name) == ("imap", "Gmail", "Work")
        secrets = vault.read_secrets(get_config().db_path)
        assert secrets[imap.secret_name(me.id)] == secrets[imap.secret_name(work.id)] == "abcdefghijklmnop"
        assert imap.secret_name(me.id) not in os.environ  # never handed to child processes

        result = await sync_mail(db, WordEmbedder())
        assert result["accounts"][ME]["synced"] == 3  # the draft is left out
        assert result["accounts"]["Work"]["synced"] == 1
        assert gmail.fetched[0] == [4, 3, 2, 1]  # newest first

        sources = await db.list_sources()
        assert sources[f"email:{ME}:900"] == 2  # Gmail's own thread: the pizza question and its reply

        again = await sync_mail(db, WordEmbedder())
        assert again["synced"] == 0 and len(gmail.fetched) == 2  # nothing new was fetched
    finally:
        await db.close()


async def test_drafts_and_deletions(gmail):
    db = await _db()
    try:
        me = await add_imap_account(db, ME, PASSWORD)
        await sync_mail(db, WordEmbedder())
        await change_account(db, me, include_drafts=True)
        assert (await sync_mail(db, WordEmbedder()))["accounts"][ME]["synced"] == 1

        del gmail.boxes[ME][3]  # deleted in Gmail: gone from All Mail
        result = await sync_mail(db, WordEmbedder())
        assert result["accounts"][ME]["marked"] == 1
    finally:
        await db.close()


async def test_a_wrong_password_keeps_nothing(gmail):
    db = await _db()
    try:
        with pytest.raises(MailUnavailable, match="App Password"):
            await add_imap_account(db, ME, "my google password")
        assert await store.list_accounts(db) == []
        assert not any(k.startswith(imap.SECRET_PREFIX) for k in vault.read_secrets(get_config().db_path))
    finally:
        await db.close()


async def test_removing_an_account_forgets_its_password(gmail):
    db = await _db()
    try:
        me = await add_imap_account(db, ME, PASSWORD)
        await store.remove_account(db, me)
        assert imap.secret_name(me.id) not in vault.read_secrets(get_config().db_path)
    finally:
        await db.close()


async def test_a_revoked_password_is_the_accounts_error_not_the_others(gmail, monkeypatch):
    db = await _db()
    try:
        await add_imap_account(db, ME, PASSWORD)
        work = await add_imap_account(db, WORK, PASSWORD)
        vault.write_secrets(get_config().db_path, {imap.secret_name(work.id): "revoked"})
        result = await sync_mail(db, WordEmbedder())
        assert result["accounts"][ME]["synced"] == 3
        assert "App Password" in result["accounts"][WORK]["error"]
    finally:
        await db.close()


# ── the dashboard and the CLI ───────────────────────────────────────────────


def test_dashboard_adds_a_gmail_account_with_an_app_password(server, gmail, monkeypatch):
    started = []

    async def start(again: bool = False) -> None:
        started.append(again)

    monkeypatch.setattr("memoreei.admin.app._start_sync", start)
    monkeypatch.setattr("memoreei.admin.app._on_mac", lambda: False)
    c = signed_in(server)
    bad = c.post("/admin/sources/email/add-imap", headers=ORIGIN,
                 data={"address": ME, "password": "nope", "label": "Home"})
    assert "App Password" in bad.text and 'role="alert"' in bad.text
    assert f'value="{ME}"' in bad.text  # typed once is enough
    good = c.post("/admin/sources/email/add-imap", headers=ORIGIN,
                  data={"address": ME, "password": PASSWORD, "label": "Home"})
    assert "Reading Home from Gmail" in good.text and started == [True]
    assert "Gmail ·" in good.text


def test_cli_adds_a_gmail_account(gmail):
    result = CliRunner().invoke(app, ["mail", "add", ME, "--app-password", "--label", "Home"], input=PASSWORD + "\n")
    assert result.exit_code == 0, result.output
    assert "Reading Home from Gmail" in result.output
    assert PASSWORD not in result.output
    listed = CliRunner().invoke(app, ["mail"])
    assert "Home" in listed.output and ME in listed.output


class DroppingIMAP:
    """imaplib.IMAP4_SSL whose FETCH dies (WinError 10054) the first `drops` times, or for
    any batch holding a uid in `poison`. Every connection made is counted."""

    drops = 0
    poison: set[int] = set()
    connections = 0
    validity = b"7"

    def __init__(self, host, port, timeout=None):
        type(self).connections += 1
        self.capabilities = ("IMAP4REV1", "X-GM-EXT-1")

    def login(self, address, password):
        return "OK", [b"in"]

    def logout(self):
        pass

    def select(self, mailbox, readonly=False):
        return "OK", [b"3"]

    def response(self, code):
        return code, [self.validity]

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [b"1 2 3 4"]
        uids = [int(u) for u in args[0].split(",")]
        if type(self).drops > 0 or self.poison & set(uids):
            type(self).drops -= 1
            raise ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")
        data = []
        for u in uids:
            data += [(f"{u} (UID {u} X-GM-THRID 9 X-GM-LABELS () BODY[] {{1}}".encode(), b"x"), b")"]
        return "OK", data


@pytest.fixture
def dropping(monkeypatch):
    DroppingIMAP.drops, DroppingIMAP.poison, DroppingIMAP.connections = 0, set(), 0
    DroppingIMAP.validity = b"7"
    monkeypatch.setattr(imap.imaplib, "IMAP4_SSL", DroppingIMAP)
    monkeypatch.setattr(imap.time, "sleep", lambda s: None)
    session = imap.Session(imap.GMAIL_HOST, ME, PASSWORD)
    session.uids("[Gmail]/All Mail")
    return session


def test_a_dropped_connection_is_opened_again_and_the_batch_asked_for_again(dropping):
    DroppingIMAP.drops = 2
    assert [f.uid for f in dropping.fetch([4, 3, 2, 1])] == [4, 3, 2, 1]
    assert DroppingIMAP.connections == 3


def test_a_batch_that_keeps_dropping_is_split_around_the_message_that_does_it(dropping):
    DroppingIMAP.poison = {3}
    assert [f.uid for f in dropping.fetch([4, 3, 2, 1])] == [4, 2, 1]
    assert dropping.skipped == [3]


def test_a_connection_that_drops_everything_gives_up_rather_than_crawl(dropping):
    DroppingIMAP.drops = 10 ** 6
    with pytest.raises(MailUnavailable, match="kept closing the connection"):
        dropping.fetch(list(range(1, 101)))
    assert DroppingIMAP.connections < 60


def test_a_mailbox_that_changed_while_reconnecting_isnt_read_with_stale_uids(dropping):
    DroppingIMAP.drops, DroppingIMAP.validity = 1, b"8"
    with pytest.raises(MailUnavailable, match="changed while it was being read"):
        dropping.fetch([1])


async def test_a_dropped_connection_is_the_accounts_error_in_words_not_errno(gmail, monkeypatch):
    db = await _db()
    try:
        await add_imap_account(db, ME, PASSWORD)

        def reset(self, uids):
            raise ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")
        monkeypatch.setattr(FakeGmail, "fetch", reset)
        result = await sync_mail(db, WordEmbedder())
        assert "kept closing the connection" in result["error"]
        assert "10054" not in result["error"]
    finally:
        await db.close()
