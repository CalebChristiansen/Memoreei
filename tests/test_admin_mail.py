"""The dashboard's Email card: a made-up Apple Mail store, made-up mail."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from memoreei.connectors.mail import accounts as store
from memoreei.connectors.mail.sync import sync_mail
from memoreei.storage.database import Database
from tests.test_admin import ORIGIN, server, signed_in  # noqa: F401 - the fixture
from tests.test_mail import OWNER, UUID, WordEmbedder, make_store


@pytest.fixture
def mail_home(tmp_path, monkeypatch) -> Path:
    """Apple Mail's files in a made-up home, which is where the dashboard looks."""
    home = tmp_path / "fakehome"
    make_store(home)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


@pytest.fixture
def syncs(monkeypatch) -> list[int]:
    """Adding an account starts a sync; here it's only counted."""
    started: list[int] = []

    async def start(again: bool = False) -> None:
        started.append(1)

    monkeypatch.setattr("memoreei.admin.app._start_sync", start)
    return started


def _db(server, fn):
    async def run():
        async with Database(db_path=server.db_path) as db:
            return await fn(db)
    return asyncio.run(run())


def _add(server) -> store.Account:
    return _db(server, lambda db: store.add_account(db, "apple_mail", OWNER, UUID))


def _sync(server, home: Path) -> dict:
    return _db(server, lambda db: sync_mail(db, WordEmbedder(), home))


def _account(server) -> store.Account | None:
    return _db(server, lambda db: store.find_account(db, OWNER))


def test_email_is_an_app_in_the_accounts_list(server, mail_home):
    r = signed_in(server).get("/admin/sources")
    assert r.status_code == 200
    rows = re.findall(r'<span class="name">(\w+)</span>', r.text)
    assert rows[:2] == ["iMessage", "Email"]  # after the others (WhatsApp, Signal: not on this Mac)
    assert 'href="/admin/sources/email">Set up' in r.text
    assert 'id="email"' not in r.text  # the accounts are on Email's own page


def test_email_shows_off_a_mac_too_where_gmail_is_added_with_an_app_password(server, mail_home, monkeypatch):
    monkeypatch.setattr("memoreei.admin.app._on_mac", lambda: False)
    c = signed_in(server)
    assert "/admin/sources/email" in c.get("/admin/sources").text
    page = c.get("/admin/sources/email").text
    assert "Full Disk Access" not in page and "App Password" in page
    assert '<details class="add-imap" open>' in page  # nothing else to do here
    _add(server)
    assert 'href="/admin/sources/email">Change' in c.get("/admin/sources").text


def test_emails_page_offers_apple_mails_accounts(server, mail_home):
    r = signed_in(server).get("/admin/sources/email")
    assert r.status_code == 200 and "<h1>Email</h1>" in r.text
    assert "Full Disk Access" in r.text and "Granted" in r.text
    card = r.text[r.text.index('id="email"'):]
    assert OWNER in card and "Gmail in Apple Mail</span>" in card
    assert f'name="location" value="{UUID}"' in card and "Read it" in card
    assert "On My Mac" not in card  # no address, nothing to read it as


def test_read_an_account_from_the_list(server, mail_home, syncs):
    c = signed_in(server)
    r = c.post("/admin/sources/email/add", headers=ORIGIN, data={"location": UUID})
    assert r.status_code == 200 and f"Reading {OWNER}" in r.text
    assert "not read yet" in r.text and "Read it" not in r.text
    assert syncs == [1]
    assert _account(server).location == UUID
    # The button says it's working the moment it's pressed, and the card takes one request at a time
    page = signed_in(server).get("/admin/sources/email").text
    assert '<span class="busy">Starting…</span>' not in page  # nothing left to read
    assert 'hx-sync="#email:drop"' in page and '<span class="busy">Saving…</span>' in page


def test_read_it_says_it_is_starting(server, mail_home):
    page = signed_in(server).get("/admin/sources/email").text
    form = page[page.index('hx-post="/admin/sources/email/add"'):]
    form = form[:form.index("</form>")]
    assert 'hx-sync="#email:drop"' in form and 'hx-disabled-elt="find button"' in form
    assert '<span class="idle">Read it</span><span class="busy">Starting…</span>' in form


def test_listing_never_walks_the_mailboxes(server, mail_home, monkeypatch):
    from memoreei.connectors.mail import apple_mail

    def walked(*args, **kwargs):
        raise AssertionError("walked a mailbox")

    monkeypatch.setattr(apple_mail, "iter_mail_files", walked)
    monkeypatch.setattr(apple_mail, "mail_files", walked)
    c = signed_in(server)
    assert "Gmail in Apple Mail" in c.get("/admin/sources/email").text
    assert c.post("/admin/sources/email/add", headers=ORIGIN, data={"location": UUID}).status_code == 200


def test_an_account_being_read_shows_it_and_asks_again(server, mail_home, monkeypatch):
    from memoreei.connectors.mail.sync import PROGRESS
    from memoreei.server import _sync_manager

    account = _add(server)
    c = signed_in(server)
    monkeypatch.setattr(_sync_manager, "again", True)  # a sync is due: it waits its turn
    r = c.get(f"/admin/sources/email/{account.id}/state")
    assert "waiting its turn" in r.text and 'hx-trigger="every 3s"' in r.text

    _sync(server, mail_home)  # what the reading has stored so far
    monkeypatch.setitem(PROGRESS, account.id, {"stored": 5, "looked": 6})
    r = c.get(f"/admin/sources/email/{account.id}/state")
    assert "5 messages · reading now" in r.text and 'hx-trigger="every 3s"' in r.text

    monkeypatch.delitem(PROGRESS, account.id)
    monkeypatch.setattr(_sync_manager, "again", False)
    r = c.get(f"/admin/sources/email/{account.id}/state")
    assert "read just now" in r.text and "hx-trigger" not in r.text  # done: it stops asking


def test_only_an_account_the_mail_app_has_can_be_added(server, mail_home, syncs):
    r = signed_in(server).post("/admin/sources/email/add", headers=ORIGIN, data={"location": "../../etc"})
    assert "no longer has that account" in r.text
    assert _account(server) is None and syncs == []


def test_adding_needs_the_dashboards_own_page(server, mail_home, syncs):
    r = signed_in(server).post("/admin/sources/email/add", headers={"Origin": "https://elsewhere.example"},
                               data={"location": UUID})
    assert r.status_code == 403 and _account(server) is None


def test_an_account_shows_its_mail_and_last_error(server, mail_home):
    account = _add(server)
    _sync(server, mail_home)
    _db(server, lambda db: store.update_account(db, account.id, last_error="Apple Mail no longer has it"))
    r = signed_in(server).get("/admin/sources/email")
    assert r.status_code == 200 and 'tile big on' in r.text
    assert "Apple Mail · 5 messages · read just now" in r.text
    assert "Apple Mail no longer has it" in r.text


def test_name_and_drafts(server, mail_home):
    account = _add(server)
    c = signed_in(server)
    r = c.post(f"/admin/sources/email/{account.id}/settings", headers=ORIGIN,
               data={"label": "  Home ", "bulk": "1", "drafts": "1"})
    assert "Home: called Home; drafts are stored from the next sync." in r.text
    assert f"{OWNER} · Apple Mail" in r.text
    changed = _account(server)
    assert changed.label == "Home" and changed.include_drafts and changed.index_bulk

    r = c.post(f"/admin/sources/email/{account.id}/settings", headers=ORIGIN, data={"label": "", "bulk": "1", "drafts": "1"})
    assert f"{OWNER}: called {OWNER}." in r.text and _account(server).label is None


def test_leaving_bulk_out_asks_before_deleting_it(server, mail_home):
    account = _add(server)
    _sync(server, mail_home)
    c = signed_in(server)
    r = c.post(f"/admin/sources/email/{account.id}/settings", headers=ORIGIN, data={"label": "Home"})
    assert "deletes the 1 newsletter and other bulk message already kept from" in r.text
    assert "Delete them and save" in r.text
    assert _account(server).index_bulk and _account(server).label is None  # nothing yet

    form = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', r.text))
    assert form == {"label": "Home", "confirm": "1"}
    r = c.post(f"/admin/sources/email/{account.id}/settings", headers=ORIGIN, data=form)
    assert "bulk mail is left out; deleted 1 message." in r.text
    after = _account(server)
    assert not after.index_bulk and after.label == "Home" and not after.include_drafts
    assert "4 messages" in r.text


def test_leaving_bulk_out_with_none_kept_just_saves(server, mail_home):
    account = _add(server)
    r = signed_in(server).post(f"/admin/sources/email/{account.id}/settings", headers=ORIGIN, data={"label": ""})
    assert "bulk mail is left out." in r.text and not _account(server).index_bulk


def test_stop_reading_keeps_the_mail(server, mail_home):
    account = _add(server)
    _sync(server, mail_home)
    r = signed_in(server).post(f"/admin/sources/email/{account.id}/remove", headers=ORIGIN)
    assert f"No longer reading {OWNER}. Its mail stays searchable." in r.text
    assert "Read it" in r.text  # offered again
    assert _account(server) is None
    assert sum(_db(server, lambda db: db.list_sources()).values()) == 5


def test_remove_deletes_the_mail_when_asked(server, mail_home):
    account = _add(server)
    _sync(server, mail_home)
    r = signed_in(server).post(f"/admin/sources/email/{account.id}/remove/delete", headers=ORIGIN)
    assert f"No longer reading {OWNER}; deleted 5 messages." in r.text
    assert _db(server, lambda db: db.list_sources()) == {}


def test_without_full_disk_access_the_card_says_so(server, monkeypatch):
    from memoreei.connectors.mail import apple_mail

    def refused(home=None):
        raise apple_mail.MailUnavailable("memoreei needs Full Disk Access to read Apple Mail's files.")

    monkeypatch.setattr(apple_mail, "found_accounts", refused)
    r = signed_in(server).get("/admin/sources/email")
    assert "Missing" in r.text and "Apple Mail's accounts show here once Memoreei has Full Disk Access" in r.text


def test_away_from_a_mac_it_says_where_mail_comes_from(server, mail_home, monkeypatch):
    monkeypatch.setattr("memoreei.admin.app._on_mac", lambda: False)
    r = signed_in(server).get("/admin/sources/email/list")
    assert "Add each Gmail account with an App Password" in r.text and "Read it" not in r.text
    assert "myaccount.google.com/apppasswords" in r.text


def test_an_email_account_alone_can_be_synced_from_the_status_page(server, mail_home):
    c = signed_in(server)
    assert 'hx-post="/admin/sync"' not in c.get("/admin/").text  # nothing to sync yet
    _add(server)
    page = c.get("/admin/").text
    button = re.search(r'<button class="sync" hx-post="/admin/sync"[^>]*>', page).group(0)
    assert "disabled" not in button
