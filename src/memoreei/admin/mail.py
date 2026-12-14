"""Email (memoreei.connectors.mail) on the dashboard: a row in the Sources page's
Accounts list like iMessage's, and its page at /admin/sources/email with the accounts
memoreei reads, the ones the mail app on this computer has that it could, and a form
for adding a Gmail account with an App Password (how Windows reads Gmail, and any
computer without Apple Mail).

The dashboard's side of `memoreei mail`, step for step, through the same functions. An
account is added from the mail app's own list, or with an App Password that is checked
by signing in once before anything is kept; removing one keeps its mail
unless the person asks to delete it too, and leaving bulk mail out asks first when that
deletes some.
"""
from __future__ import annotations

import asyncio
from typing import Any

from starlette.requests import Request
from starlette.responses import Response

from memoreei.connectors.mail.imap import APP_PASSWORDS_URL

LABEL_MAX = 64
# As the catalog describes a connector, for the Accounts row and the page's head.
EMAIL = {
    "key": "email",
    "short": "Email",
    "icon": "E",
    "blurb": "Reads your mail, for each account you choose: from Apple Mail on a Mac, or "
             "straight from Gmail with an App Password. Read-only; nothing is sent anywhere.",
}


async def _db() -> Any:
    from memoreei.server import _get_db

    return await _get_db()


def _found() -> tuple[list[Any], str | None]:
    """The accounts the mail app here has, and why they couldn't be read if they couldn't.
    Apple Mail is the only reader so far, so elsewhere there's nothing to find."""
    from memoreei.admin.app import _on_mac
    from memoreei.connectors.mail.apple_mail import MailUnavailable, found_accounts

    if not _on_mac():
        return [], None
    try:
        return found_accounts(), None
    except MailUnavailable as exc:
        return [], str(exc)


async def email_row() -> dict[str, Any] | None:
    """Email's row in the Accounts list: everywhere, since a Gmail account can be read
    with an App Password on any computer."""
    from memoreei.connectors.mail.accounts import list_accounts

    added = await list_accounts(await _db())
    return {**EMAIL, "configured": bool(added)}


async def _row(db: Any, account: Any) -> dict[str, Any]:
    """An account as its row shows it: what's kept, and whether it's being read now or
    waiting its turn (then the row asks again every few seconds)."""
    from memoreei.connectors.mail.accounts import held_count
    from memoreei.connectors.mail.sync import PROGRESS
    from memoreei.server import _sync_manager

    reading = account.id in PROGRESS
    waiting = (not reading and account.last_synced_at is None and not account.last_error
               and (_sync_manager.running or _sync_manager.again))
    return {"a": account, "held": await held_count(db, account), "reading": reading, "waiting": waiting}


async def mail_context() -> dict[str, Any]:
    """What _mail.html shows. Quick, however big the mailboxes: nothing here walks them."""
    from memoreei.admin.app import _on_mac
    from memoreei.connectors.mail.accounts import list_accounts

    db = await _db()
    added = await list_accounts(db)
    found, found_error = await asyncio.to_thread(_found)
    read = {(a.kind, a.location) for a in added}
    return {
        "mail_accounts": [await _row(db, a) for a in added],
        "mail_found": [f for f in found if ("apple_mail", f.location) not in read],
        "mail_found_error": found_error,
        "mail_on_mac": _on_mac(),
        "app_passwords_url": APP_PASSWORDS_URL,
    }


def _page(request: Request, template: str, **context: Any) -> Response:
    from memoreei.admin.app import _page as page

    return page(request, template, **context)


async def _card(request: Request, **extra: Any) -> Response:
    return _page(request, "_mail.html", **await mail_context(), **extra)


async def _account(request: Request) -> Any:
    from memoreei.connectors.mail.accounts import list_accounts

    wanted = request.path_params["id"]
    return next((a for a in await list_accounts(await _db()) if a.id == wanted), None)


async def email_page(request: Request) -> Response:
    context = await mail_context()
    return _page(request, "email.html", nav="sources", c=EMAIL, configured=bool(context["mail_accounts"]),
                 **context)


async def listing(request: Request) -> Response:
    return await _card(request)


async def state(request: Request) -> Response:
    """One account's line, polled while it's being read or waiting to be."""
    account = await _account(request)
    if account is None:
        return _page(request, "_mail_state.html", row=None)
    return _page(request, "_mail_state.html", row=await _row(await _db(), account))


async def add(request: Request) -> Response:
    """Read an account the mail app has, picked from its list, and read it now."""
    from memoreei.admin.app import _start_sync
    from memoreei.connectors.mail.accounts import add_account

    location = str((await request.form()).get("location", ""))
    found, error = await asyncio.to_thread(_found)
    match = next((f for f in found if f.location == location), None)
    if match is None:
        return await _card(request, mail_error=error or "Apple Mail no longer has that account here.")
    account = await add_account(await _db(), "apple_mail", match.address, match.location)
    await _start_sync(again=True)
    return await _card(request, mail_notice=f"Reading {account.name}. Its line below counts what's stored; "
                                            "a big mailbox takes hours the first time.")


async def add_imap(request: Request) -> Response:
    """A Gmail account by its address and an App Password: signed in to once, here and
    now, so a typo is said at once rather than at the next sync."""
    from memoreei.admin.app import _start_sync
    from memoreei.connectors.mail import add_imap_account
    from memoreei.connectors.mail.apple_mail import MailUnavailable

    form = await request.form()
    address = str(form.get("address", "")).strip()
    label = str(form.get("label", "")).strip()[:LABEL_MAX] or None
    try:
        account = await add_imap_account(await _db(), address, str(form.get("password", "")), label)
    except MailUnavailable as exc:
        return await _card(request, mail_error=str(exc), imap_address=address, imap_label=label or "")
    await _start_sync(again=True)
    return await _card(request, mail_notice=f"Reading {account.name} from Gmail. Its line below counts "
                                            "what's stored; a big mailbox takes hours the first time.")


async def settings(request: Request) -> Response:
    """Name, bulk mail and drafts. Leaving bulk out deletes the bulk mail already kept, so
    when there is some, the card asks first, with the form's values carried over."""
    from memoreei.connectors.mail import bulk_held, change_account

    account = await _account(request)
    if account is None:
        return await _card(request, mail_error="That account has been removed.")
    form = await request.form()
    label = str(form.get("label", "")).strip()[:LABEL_MAX]
    bulk = form.get("bulk") == "1"
    drafts = form.get("drafts") == "1"
    db = await _db()
    if account.index_bulk and not bulk and form.get("confirm") != "1":
        doomed = await bulk_held(db, account)
        if doomed:
            return await _card(request, mail_confirm={
                "id": account.id, "name": account.name, "count": doomed,
                "label": label, "drafts": drafts})
    changed = await change_account(db, account, label=label, index_bulk=bulk, include_drafts=drafts)
    said = []
    if "label" in changed:
        said.append(f"called {changed['label'] or account.address}")
    if "index_bulk" in changed:
        said.append("bulk mail is stored from the next sync" if bulk else
                    f"bulk mail is left out; deleted {_messages(changed['deleted'])}"
                    if changed["deleted"] else "bulk mail is left out")
    if "include_drafts" in changed:
        said.append("drafts are " + ("stored from the next sync" if drafts else "left out from now on"))
    name = changed.get("label") or (account.address if "label" in changed else account.name)
    return await _card(request, mail_notice=f"{name}: " + ("; ".join(said) if said else "nothing changed") + ".")


async def remove(request: Request) -> Response:
    """Stop reading an account; with /delete, delete the mail kept from it as well."""
    from memoreei.connectors.mail.accounts import remove_account

    account = await _account(request)
    if account is None:
        return await _card(request)
    delete = request.path_params.get("how") == "delete"
    deleted = await remove_account(await _db(), account, delete_mail=delete)
    return await _card(request, mail_notice=f"No longer reading {account.name}"
                       + (f"; deleted {_messages(deleted)}." if delete else ". Its mail stays searchable."))


def _messages(n: int) -> str:
    return f"{n} message" + ("" if n == 1 else "s")


def routes() -> list:
    """Listed before /sources/{key}, which would otherwise take /sources/email."""
    from starlette.routing import Route

    return [
        Route("/sources/email", email_page),
        Route("/sources/email/list", listing),
        Route("/sources/email/{id:int}/state", state),
        Route("/sources/email/add", add, methods=["POST"]),
        Route("/sources/email/add-imap", add_imap, methods=["POST"]),
        Route("/sources/email/{id:int}/settings", settings, methods=["POST"]),
        Route("/sources/email/{id:int}/remove", remove, methods=["POST"]),
        Route("/sources/email/{id:int}/remove/{how:str}", remove, methods=["POST"]),
    ]
