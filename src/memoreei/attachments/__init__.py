"""Attachments: photos, videos, voice notes and files, kept and made searchable.

Off unless asked for, per source, by MEMOREEI_ATTACHMENTS in config.env ("imessage,email",
or "all"); the Sources page has a checkbox for each source and one for all of them. For a
source that's on:

  * every attachment it has (its history too, newest first) is queued (``store``),
  * a copy is kept inside memoreei.db, which is encrypted like everything else in it, up
    to MEMOREEI_ATTACHMENTS_MAX_MB a file (100 by default; bigger ones are read, not kept),
  * its words are found (``extract``): the text of a PDF or a document, the text in a
    photo (the system's own OCR), and what is said in a video or a voice note (Whisper,
    on this computer),
  * and those words become memories in the same chat as the message they came with, so
    search finds "the photo of the wifi password" and get_context shows who sent it.

Nothing is sent anywhere: the OCR and the speech model run here. The speech model is
fetched once, the first time something needs hearing (MEMOREEI_TRANSCRIBE_MODEL, "base"
by default; "off" stops videos and voice notes from being transcribed).

Settings are read from config.env on each look, like stay-awake, so a change on the
Sources page reaches a running server at its next sync, with no restart.
"""
from __future__ import annotations

SETTING = "MEMOREEI_ATTACHMENTS"
MAX_MB_SETTING = "MEMOREEI_ATTACHMENTS_MAX_MB"
DEFAULT_MAX_MB = 100

# The sources that can keep attachments, by source prefix, and what each is called. Apple
# Notes' attachments aren't read yet.
PLATFORMS: dict[str, str] = {
    "imessage": "iMessage",
    "whatsapp": "WhatsApp",
    "signal": "Signal",
    "email": "Email",
}

_ALL = {"all", "1", "true", "yes", "on"}


def _wanted() -> set[str]:
    from memoreei.config import live_setting

    return {w.strip().lower() for w in live_setting(SETTING).split(",") if w.strip()}


def enabled(platform: str) -> bool:
    """Whether attachments are kept from *platform* (a source prefix)."""
    if platform not in PLATFORMS:
        return False
    wanted = _wanted()
    return bool(wanted & ({platform} | _ALL))


def enabled_platforms() -> list[str]:
    return [p for p in PLATFORMS if enabled(p)]


def all_enabled() -> bool:
    return bool(_wanted() & _ALL)


def setting_for(platform: str | None, on: bool) -> str:
    """MEMOREEI_ATTACHMENTS after turning *platform* (None: every source) on or off."""
    if platform is None:
        return "all" if on else ""
    current = set(enabled_platforms())
    if on:
        current.add(platform)
    else:
        current.discard(platform)
    if current >= set(PLATFORMS):
        return "all"
    return ",".join(p for p in PLATFORMS if p in current)


def max_bytes() -> int:
    """The largest file a copy is kept of. Bigger ones are still read for their words."""
    from memoreei.config import live_setting

    try:
        mb = float(live_setting(MAX_MB_SETTING) or DEFAULT_MAX_MB)
    except ValueError:
        mb = DEFAULT_MAX_MB
    return max(0, int(mb * 1024 * 1024))


async def set_enabled(db: object, platform: str | None, on: bool) -> None:
    """Turn attachments on or off for one source (None: for every source), as the Sources
    page and `memoreei attachments on|off` do.

    Turning mail on reads each email account's mail again at the next sync, for the
    attachments of what was stored before (nothing is stored twice). Turning a source off
    stops reading its attachments; the copies and words kept so far stay.
    """
    from memoreei.config import save_settings

    was = set(enabled_platforms())
    save_settings([(SETTING, setting_for(platform, on))])
    if on and "email" in set(enabled_platforms()) - was:
        from memoreei.connectors.mail.accounts import forget_seen, list_accounts

        for account in await list_accounts(db):  # type: ignore[arg-type]
            await forget_seen(db, account.id)  # type: ignore[arg-type]
