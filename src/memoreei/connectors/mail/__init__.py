"""Email accounts as a source, several at once, read from the mail app that already has them.

See docs/proposals/gmail-source.md. Today: Apple Mail's files (apple_mail). Each thread is
a source, ``email:<address>:<thread>``.
"""
from memoreei.connectors.mail.sync import bulk_held, change_account, delete_bulk, sync_account, sync_mail

__all__ = ["bulk_held", "change_account", "delete_bulk", "sync_account", "sync_mail"]
