"""Email accounts as a source, several at once, read from the mail app that already has them,
or over IMAP with an App Password where there's none (Windows, a headless box).

See docs/proposals/gmail-source.md. Readers: Apple Mail's files (apple_mail) and IMAP
(imap). Each thread is a source, ``email:<address>:<thread>``.
"""
from memoreei.connectors.mail.sync import (
    add_imap_account,
    bulk_held,
    change_account,
    delete_bulk,
    sync_account,
    sync_mail,
)

__all__ = ["add_imap_account", "bulk_held", "change_account", "delete_bulk", "sync_account", "sync_mail"]
