from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, AsyncIterator

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field
from typing_extensions import Annotated, Literal

from memoreei.schemas import Context, SearchResult, Sources
from mcp.server.transport_security import TransportSecuritySettings

from memoreei.config import get_config
from memoreei.imports import import_and_register
from memoreei.search.embeddings import get_provider
from memoreei.storage.database import Database
from memoreei.sync_manager import SyncManager
from memoreei.tools.memory_tools import MemoryTools

if TYPE_CHECKING:
    from memoreei.auth import Verifier

# Lazily initialized singletons
_db: Database | None = None
_tools: MemoryTools | None = None
_sync_manager = SyncManager()


async def _get_tools() -> MemoryTools:
    global _db, _tools
    if _tools is None:
        db = Database(db_path=get_config().db_path)
        connecting = asyncio.ensure_future(db.connect())
        try:
            await asyncio.shield(connecting)
        except asyncio.CancelledError:
            # Finish connecting and close, rather than leave a connection's thread
            # running with nobody to close it (startup warming is cancelled at shutdown).
            try:
                await connecting
                await db.close()
            except Exception:
                pass
            raise
        # Startup warming, the sync loop and a request can all get here at once: the
        # first to finish connecting wins, so there is one Database and one index.
        if _tools is None:
            _db, _tools = db, MemoryTools(db=db, embedder=get_provider())
        else:
            await db.close()
    return _tools


async def _get_db() -> Database:
    await _get_tools()
    assert _db is not None
    return _db


@asynccontextmanager
async def _auto_sync() -> AsyncIterator[None]:
    """Run the background sync loop for as long as the server runs.

    The loop checks AUTO_SYNC each round, so it can be switched on while running.
    """
    task = asyncio.create_task(_sync_manager.auto_sync_loop(_get_tools, get_config))
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


@asynccontextmanager
async def _warm_search() -> AsyncIterator[None]:
    """Load the embedding model and the vector index in the background at startup.

    Otherwise the first search after a start pays for both: about 25 s for 100k-odd memories
    on an Intel MacBook Air, which is most of what an MCP client will wait.
    """

    async def warm() -> None:
        tools = await _get_tools()
        await asyncio.gather(tools.embedder.warm(), tools.db.warm_vectors())

    task = asyncio.create_task(warm())
    task.add_done_callback(
        lambda t: t.cancelled() or t.exception() is None
        or print(f"[server] Warming search failed: {t.exception()!r}", file=sys.stderr)
    )
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


@asynccontextmanager
async def _push_to_peers() -> AsyncIterator[None]:
    """Push to paired memoreeis in the background (memoreei.peers), when there are any."""
    from memoreei.peers.push import pusher

    task = asyncio.create_task(pusher.run(_get_tools))
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


@asynccontextmanager
async def _read_attachments() -> AsyncIterator[None]:
    """Attachments are read in the background after each sync (memoreei.attachments); the
    reading stops with the server."""
    from memoreei.attachments.worker import worker

    try:
        yield
    finally:
        await worker.stop()


@asynccontextmanager
async def _lifespan(server: FastMCP) -> AsyncIterator[None]:  # type: ignore[type-arg]
    async with _auto_sync(), _warm_search(), _read_attachments():
        yield


# -- What a client is told -----------------------------------------------------------
#
# Written for the smallest model likely to call these: every parameter says what it
# takes, with an example, and anything surprising comes back in a ``note`` rather than
# as an empty list to be guessed at.

INSTRUCTIONS = """\
Memoreei searches one person's own messages: iMessage, WhatsApp, Signal and any other \
apps they have connected. They are the owner, and appear in results as sender "me".

To answer a question about their messages:
1. Call search_memoreei. Put a few distinctive words in query. If the question is about \
someone, put that person in participant: a first name, a full name or a phone number all \
work. Keep names out of query. Email ranks a little below chats; if the question is \
about mail, pass weights {"email": 1}.
2. Read each result's sender, chat and date. If a result looks right but you need what \
was said around it (a reply, what "it" means), call get_context with its id.
3. If results is empty, read note: it says why. Try other words, a shorter name or fewer \
filters before deciding the messages don't say.
4. Answer from what the messages say, with who said it and when. If nothing was found, \
say so; don't guess. A result with a mark ("deleted in Signal on …", "expired in \
Signal") was taken back or disappeared in its app after memoreei kept it: say so when \
you quote it.
"""


# Say when no result contains all of the query's words (MemoryTools.search_memoreei).
WEAK_MATCH_NOTE = False
# Let keyword matches with only some of the query's words fill in (Database.search_fts).
ANY_WORDS = True


async def search_memoreei(
    query: Annotated[str, Field(
        description="What to look for, in a few words: 'credit card recommendation', "
                    "'dinner Saturday'. Leave people's names out; use participant for who.")],
    participant: Annotated[str | None, Field(
        description="Whose messages to search: a name ('Jane Doe'), part of one ('Jane', "
                    "'jan do'), a phone number in any format ('+1 202 555 0142', "
                    "'2025550142') or an email address. One name finds the person on "
                    "every app; 'me' is the owner.")] = None,
    participant_scope: Annotated[Literal["conversation", "sent", "any_chat"], Field(
        description="How much of participant's messages to search. 'conversation' "
                    "(default): what they wrote anywhere, plus both sides of the owner's "
                    "one-to-one chats with them. 'sent': only what they wrote. "
                    "'any_chat': everything in every chat they are in, groups included.")] = "conversation",
    after: Annotated[str | None, Field(
        description="Only messages on or after this date: 'YYYY-MM-DD' or "
                    "'YYYY-MM-DDTHH:MM', in the owner's time zone.")] = None,
    before: Annotated[str | None, Field(
        description="Only messages on or before this date: 'YYYY-MM-DD' (the whole day "
                    "counts) or 'YYYY-MM-DDTHH:MM'.")] = None,
    source: Annotated[str | None, Field(
        description="Only one app ('imessage', 'whatsapp', 'signal', …) or one chat, by "
                    "a result's source. For a person, use participant instead.")] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="How many results. Default 10.")] = 10,
    weights: Annotated[dict[str, float] | None, Field(
        description="Rank kinds of source up or down for this search only. Keys are a kind "
                    "('email'), an account or chat ('email:<address>') or one source; the "
                    "most specific key wins. 'bulk' is newsletters and other bulk mail, on "
                    "top of its source's weight. 1 is normal, 0 leaves it out, up to 2. "
                    "Defaults: email 0.95, bulk 0.75, everything else 1. Example: "
                    "{'email': 1, 'bulk': 1} ranks mail like chats.")] = None,
) -> SearchResult:
    """Search the owner's messages by meaning and by keyword, best match first.

    Every filter narrows the search before it ranks anything, so a filtered search
    finds the best matches within those messages. If results is empty or note is
    set, note says why and what to try.
    """
    tools = await _get_tools()
    return await tools.search_memoreei(  # type: ignore[return-value]
        query=query,
        limit=limit,
        source=source,
        participant=participant,
        participant_scope=participant_scope,
        after=after,
        before=before,
        weak_match_note=WEAK_MATCH_NOTE,
        any_words=ANY_WORDS,
        weights=weights,
    )


async def get_context(
    memory_id: Annotated[str, Field(description="The id of a search result, exactly as given")],
    before: Annotated[int, Field(ge=0, le=50, description="Messages before it. Default 5.")] = 5,
    after: Annotated[int, Field(ge=0, le=50, description="Messages after it. Default 5.")] = 5,
) -> Context:
    """The messages around one message, in its chat, oldest first; it has hit: true.

    Use it when a search result is relevant but needs what was said around it: the
    question it answers, the reply, what "it" refers to.
    """
    tools = await _get_tools()
    return await tools.get_context(memory_id=memory_id, before=before, after=after)  # type: ignore[return-value]


async def add_memoreei(
    content: str,
    source: str = "manual",
    metadata: dict | None = None,
) -> dict:
    """Add a manual memory/note to your personal memory store.

    Args:
        content: The text content to remember
        source: Source label for this memory (default: 'manual')
        metadata: Optional key-value metadata to attach
    """
    tools = await _get_tools()
    return await tools.add_memoreei(content=content, source=source, metadata=metadata)


async def list_sources(
    name: Annotated[str | None, Field(
        description="Only people and groups whose name matches, like participant does "
                    "('Jane', 'jan do').")] = None,
    limit: Annotated[int, Field(ge=1, le=200, description="How many people, and how many "
                                                         "groups. Default 30.")] = 30,
) -> Sources:
    """Who is in the archive: the most-messaged people with their chats, the busiest
    group chats, and the platforms.

    Not needed before searching: search_memoreei finds people by name or number itself.
    """
    tools = await _get_tools()
    return await tools.list_sources(name=name, limit=limit)  # type: ignore[return-value]


async def refresh_memoreei() -> dict:
    """Trigger an immediate sync of all configured sources and return new message count."""
    tools = await _get_tools()
    count = await _sync_manager.refresh_all(tools)
    return {"status": "ok", "new_messages": count}


async def sync_all() -> dict:
    """Sync every configured connector and return counts per source.

    Iterates over all connectors that have sufficient configuration (Discord,
    Telegram, Matrix, Slack, email, Mastodon) and syncs each one.
    """
    tools = await _get_tools()
    cfg = get_config()
    results: dict[str, int] = {}
    for source in cfg.configured_connectors():
        results[source] = await _sync_manager.sync_source(source, tools)
    return {"status": "ok", "synced": results, "total": sum(results.values())}


async def sync_discord(channel_id: str | None = None) -> dict:
    """Sync recent Discord messages from the configured channel.

    Args:
        channel_id: Discord channel ID to sync (uses DISCORD_CHANNEL_ID env var if not provided)
    """
    tools = await _get_tools()
    return await tools.sync_discord_tool(channel_id=channel_id)


async def sync_telegram(chat_id: str | None = None) -> dict:
    """Sync new Telegram messages received by the bot into memory.

    Uses the Telegram Bot API (getUpdates) to fetch messages sent to the bot
    since the last sync. Requires TELEGRAM_BOT_TOKEN in environment.

    Args:
        chat_id: Telegram chat ID to filter (positive = user DM, negative = group).
                 Syncs all chats if not provided. Uses TELEGRAM_CHAT_ID env var as default.
    """
    tools = await _get_tools()
    return await tools.sync_telegram_tool(chat_id=chat_id)


async def sync_matrix(room_id: str | None = None) -> dict:
    """Sync Matrix room messages into memory using the Matrix Client-Server API.

    Fetches messages from a Matrix room and stores them for search. Uses
    a per-room pagination token checkpoint to avoid re-ingesting messages.

    Requires environment variables:
        MATRIX_HOMESERVER    - e.g. https://matrix.org
        MATRIX_ACCESS_TOKEN  - user access token
        MATRIX_ROOM_ID       - default room to sync (optional if room_id provided)

    Args:
        room_id: Matrix room ID to sync (e.g. !abc123:matrix.org).
                 Uses MATRIX_ROOM_ID env var if not provided.
    """
    tools = await _get_tools()
    return await tools.sync_matrix_tool(room_id=room_id)


async def sync_slack(channel_id: str | None = None) -> dict:
    """Sync recent Slack messages from the configured channel into memory.

    Uses the Slack Web API (conversations.history) to fetch messages since the
    last sync. Requires a bot token with channels:history and users:read scopes.

    Requires environment variables:
        SLACK_BOT_TOKEN    - Slack bot token (xoxb-...)
        SLACK_CHANNEL_ID   - default channel to sync (optional if channel_id provided)

    Args:
        channel_id: Slack channel ID to sync (e.g. C1234567890).
                    Uses SLACK_CHANNEL_ID env var if not provided.
    """
    tools = await _get_tools()
    return await tools.sync_slack_tool(channel_id=channel_id)


async def sync_email(folder: str = "INBOX", max_emails: int = 200) -> dict:
    """Sync Gmail messages into memory via IMAP.

    Fetches emails from a Gmail folder and stores them for search. Uses a
    per-folder UID checkpoint to avoid re-ingesting messages on subsequent syncs.

    Requires environment variables:
        GMAIL_EMAIL        - Gmail address (e.g. you@gmail.com)
        GMAIL_APP_PASSWORD - Gmail App Password (required if 2FA is enabled).
                             Create one at https://myaccount.google.com/apppasswords
                             GMAIL_PASSWORD may be used instead for non-2FA accounts,
                             but Google has deprecated plain-password IMAP access.

    Args:
        folder:     IMAP folder to sync (default: 'INBOX'). Other options: '[Gmail]/Sent Mail',
                    '[Gmail]/All Mail', etc.
        max_emails: Maximum number of emails to ingest per sync (default: 200).
    """
    tools = await _get_tools()
    return await tools.sync_email_tool(folder=folder, max_emails=max_emails)


async def sync_mastodon(
    instance: str | None = None,
    hashtag: str | None = None,
    access_token: str | None = None,
) -> dict:
    """Sync recent Mastodon posts from a public or hashtag timeline into memory.

    Uses the Mastodon REST API. Public and hashtag timelines require no authentication.
    An access token is only needed for home timeline or private accounts.

    Optional environment variables:
        MASTODON_INSTANCE     - Mastodon instance URL (default: https://mastodon.social)
        MASTODON_HASHTAG      - default hashtag to sync (without #)
        MASTODON_ACCESS_TOKEN - access token for authenticated requests (optional)

    Args:
        instance:     Mastodon instance base URL (e.g. https://fosstodon.org).
                      Uses MASTODON_INSTANCE env var if not provided.
        hashtag:      Hashtag to sync (without #, e.g. 'python').
                      Uses MASTODON_HASHTAG env var or public timeline if not provided.
        access_token: OAuth access token. Uses MASTODON_ACCESS_TOKEN env var if not provided.
    """
    tools = await _get_tools()
    return await tools.sync_mastodon_tool(
        instance=instance, hashtag=hashtag, access_token=access_token
    )


async def sync_imessage(chat_name: str | None = None) -> dict:
    """Sync iMessage/SMS conversations from the local macOS Messages database.

    Reads ~/Library/Messages/chat.db in read-only mode. macOS only — returns
    an error dict on other platforms without raising.

    Requires Full Disk Access for the program running this server, granted in System
    Settings → Privacy & Security → Full Disk Access (`memoreei service grant-access`
    opens it with the right file shown).

    The path to chat.db can be overridden with the IMESSAGE_DB_PATH env var.

    Args:
        chat_name: Optional filter — only sync messages from this chat/contact.
                   Matches against chat_identifier (e.g. '+1234567890') or display name.
    """
    tools = await _get_tools()
    return await tools.sync_imessage_tool(chat_name=chat_name)


async def sync_whatsapp() -> dict:
    """Sync WhatsApp chats from WhatsApp for Mac's database on this machine.

    Reads ChatStorage.sqlite read-only: WhatsApp for Mac's, or the file WHATSAPP_DB_PATH
    names, such as the one in an iPhone backup. Texts, captions, shared links and
    document names are kept; stickers, voice notes and reactions have no words to keep.
    """
    tools = await _get_tools()
    return await tools.sync_whatsapp_tool()


async def sync_notes() -> dict:
    """Sync Apple Notes from Notes' own database on this Mac.

    Reads NoteStore.sqlite read-only (or the file NOTES_DB_PATH names): every note in
    iCloud and On My Mac, cut into searchable parts. Edited notes replace their old
    text; notes moved to Recently Deleted are marked deleted. Locked notes give only
    their title. Never writes to Notes.
    """
    tools = await _get_tools()
    return await tools.sync_notes_tool()


async def sync_signal() -> dict:
    """Sync Signal from Signal Desktop's database on this computer.

    Needs Signal connected first (the dashboard's Sources page, or `memoreei setup
    signal`), which reads Signal's database key from the system keyring once. Texts,
    captions, links, group changes and calls are kept, reactions and edits follow
    the message they belong to. Disappearing messages are kept, and a message deleted
    or expired in Signal is kept and marked so, unless MEMOREEI_MIRROR_DELETIONS says
    to follow Signal instead.
    """
    tools = await _get_tools()
    return await tools.sync_signal_tool()


async def import_sms_backup(file_path: str) -> dict:
    """Import SMS/MMS messages from an Android SMS Backup & Restore XML file.
    Works with the 'SMS Backup & Restore' app (most popular on Google Play).

    Args:
        file_path: Path to the XML backup file
    """
    tools = await _get_tools()
    return await import_and_register(tools, "sms", file_path)


async def import_discord_package(package_path: str) -> dict:
    """Import a Discord Data Package (GDPR export). Imports all messages from all channels and DMs.

    Request your data at Discord Settings > Privacy & Safety > Request All of My Data.
    Once downloaded, extract the ZIP or pass it directly — both are supported.

    Args:
        package_path: Path to extracted data package folder or ZIP file
    """
    tools = await _get_tools()
    return await import_and_register(tools, "discord-package", package_path)


async def import_messenger(data_path: str) -> dict:
    """Import Facebook Messenger messages from a data download (GDPR export, JSON format).
    Download from: Facebook Settings > Your Information > Download Your Information.
    Args:
        data_path: Path to the extracted Messenger data folder (containing messages/inbox/)
    """
    tools = await _get_tools()
    return await import_and_register(tools, "messenger", data_path)


async def import_json_file(
    file_path: str,
    content_field: str,
    sender_field: str = "",
    timestamp_field: str = "",
    source_label: str = "json-import",
) -> dict:
    """Import messages from any JSON file. Provide field names for your data format.

    Supports JSON arrays, JSON-lines format, and wrapped objects. Covers Google Chat
    takeout, Google Hangouts exports, LinkedIn data, and any custom JSON format.

    Args:
        file_path: Path to the JSON or JSON-lines file
        content_field: Field name containing the message text (required)
        sender_field: Field name containing the sender name (optional)
        timestamp_field: Field name containing the timestamp (optional, auto-detects format)
        source_label: Label to tag imported messages with (default: 'json-import')
    """
    tools = await _get_tools()
    return await import_and_register(
        tools,
        "json",
        file_path,
        {
            "content_field": content_field,
            "sender_field": sender_field,
            "timestamp_field": timestamp_field,
            "source_label": source_label,
        },
    )


async def import_csv_file(
    file_path: str,
    content_column: str,
    sender_column: str = "",
    timestamp_column: str = "",
    source_label: str = "csv-import",
) -> dict:
    """Import messages from any CSV file. Provide column names for your data format.

    Auto-detects delimiter (comma, tab, semicolon). Supports header rows.
    Covers LinkedIn exports, any spreadsheet or custom CSV format.

    Args:
        file_path: Path to the CSV, TSV, or delimited file
        content_column: Column name containing the message text (required)
        sender_column: Column name containing the sender name (optional)
        timestamp_column: Column name containing the timestamp (optional, auto-detects format)
        source_label: Label to tag imported messages with (default: 'csv-import')
    """
    tools = await _get_tools()
    return await import_and_register(
        tools,
        "csv",
        file_path,
        {
            "content_column": content_column,
            "sender_column": sender_column,
            "timestamp_column": timestamp_column,
            "source_label": source_label,
        },
    )


async def sync_contacts() -> dict:
    """Sync contacts from macOS AddressBook into the contacts table.

    Maps phone numbers and email addresses to display names so that search
    results and source listings show contact names instead of raw identifiers.
    macOS only — returns an empty result on other platforms.
    """
    tools = await _get_tools()
    return await tools.sync_contacts_tool()


async def import_contacts_vcf(file_path: str) -> dict:
    """Import contacts from a vCard (.vcf) file.

    Export from macOS Contacts: File → Export → Export vCard.
    Maps phone numbers and email addresses to display names.

    Args:
        file_path: Path to the .vcf file
    """
    tools = await _get_tools()
    return await import_and_register(tools, "contacts-vcf", file_path)


async def import_instagram(data_path: str) -> dict:
    """Import Instagram DMs from a data download (GDPR export, JSON format).
    Download at: Instagram Settings > Accounts Center > Your Information > Download Your Information.
    Args:
        data_path: Path to the extracted Instagram data folder (containing your_instagram_activity/)
    """
    tools = await _get_tools()
    return await import_and_register(tools, "instagram", data_path)


async def sync() -> dict:
    """Refresh memory from the sources configured on the server.

    Runs every connector set up in the server's config, and re-reads any import files
    that were registered on the server and have changed since. Takes no arguments:
    it can only refresh what the server's owner has already set up.
    """
    tools = await _get_tools()
    return await _sync_manager.sync_everything(tools)


# Every tool, for the local (stdio) server.
LOCAL_TOOLS = [
    search_memoreei,
    get_context,
    add_memoreei,
    list_sources,
    sync,
    refresh_memoreei,
    sync_all,
    sync_discord,
    sync_telegram,
    sync_matrix,
    sync_slack,
    sync_email,
    sync_mastodon,
    sync_imessage,
    sync_whatsapp,
    sync_notes,
    sync_signal,
    import_sms_backup,
    import_discord_package,
    import_messenger,
    import_json_file,
    import_csv_file,
    sync_contacts,
    import_contacts_vcf,
    import_instagram,
]

# The network surface: read what is already stored, plus one argument-free refresh.
# Nothing here takes a path, a token or new content.
NETWORK_TOOLS = [search_memoreei, get_context, list_sources, sync]


ANNOTATIONS = {
    "search_memoreei": ToolAnnotations(title="Search messages", readOnlyHint=True, openWorldHint=False),
    "get_context": ToolAnnotations(title="Read around a message", readOnlyHint=True, openWorldHint=False),
    "list_sources": ToolAnnotations(title="List people and chats", readOnlyHint=True, openWorldHint=False),
    "sync": ToolAnnotations(title="Fetch new messages", readOnlyHint=False, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False),
}


# Names small models reach for instead of the real ones, seen in the eval: mapped rather
# than refused, since the meaning is plain and a retry costs a whole model turn.
ALIASES: dict[str, dict[str, str]] = {
    "search_memoreei": {
        "person": "participant", "sender": "participant", "contact": "participant",
        "who": "participant", "from": "participant", "with": "participant",
        "scope": "participant_scope", "q": "query", "text": "query", "search": "query",
        "since": "after", "from_date": "after", "start_date": "after", "start": "after",
        "until": "before", "to_date": "before", "end_date": "before", "end": "before",
        "platform": "source", "app": "source", "max_results": "limit", "n": "limit", "k": "limit",
        "weight": "weights", "source_weights": "weights",
    },
    "get_context": {"id": "memory_id", "message_id": "memory_id", "memoryid": "memory_id",
                    "result_id": "memory_id", "source_id": "memory_id"},
    "list_sources": {"query": "name", "participant": "name", "person": "name"},
}
# get_context: one number for both sides
_WINDOW = {"window", "radius", "context", "around", "n", "limit", "count"}


class _Server(FastMCP):  # type: ignore[type-arg]
    """FastMCP that maps known stand-in parameter names and refuses unknown ones.

    The SDK drops arguments it doesn't know without a word, so a small model's
    `person: "Jane"` became an unfiltered search that looked like an answer.

    Its instructions are read afresh for each session (each request, over HTTP), so
    they can say that Memoreei Cloud has cut this computer off for billing
    (memoreei.cloud.standing) while that's true, and only then.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        low = self._mcp_server
        base = low.create_initialization_options

        def create_initialization_options(*a: Any, **kw: Any) -> Any:
            options = base(*a, **kw)
            from memoreei.cloud.standing import mcp_note

            note = mcp_note()
            if note and options.instructions is not None:
                options = options.model_copy(update={"instructions": options.instructions + note})
            return options

        low.create_initialization_options = create_initialization_options  # type: ignore[method-assign]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        tool = self._tool_manager.get_tool(name)
        if tool is not None and arguments:
            arguments = _fix_arguments(name, set(tool.parameters.get("properties", {})), arguments)
        return await super().call_tool(name, arguments)


def _fix_arguments(tool: str, known: set[str], arguments: dict[str, Any]) -> dict[str, Any]:
    import difflib

    aliases = ALIASES.get(tool, {})
    fixed: dict[str, Any] = {}
    unknown = []
    for key, value in arguments.items():
        if key in known:
            fixed[key] = value
        elif aliases.get(key.lower()) in known and aliases[key.lower()] not in arguments:
            fixed.setdefault(aliases[key.lower()], value)
        elif tool == "get_context" and key.lower() in _WINDOW and isinstance(value, int):
            fixed.setdefault("before", value)
            fixed.setdefault("after", value)
        else:
            unknown.append(key)
    if unknown:
        hints = []
        for key in unknown:
            close = difflib.get_close_matches(key, sorted(known), n=1, cutoff=0.5)
            hints.append(f"{key!r}" + (f" (did you mean {close[0]!r}?)" if close else ""))
        raise ValueError(
            f"{tool} has no parameter {', '.join(hints)}. It takes: {', '.join(sorted(known))}."
        )
    return fixed


def _add_tools(server: FastMCP, tools: list) -> None:  # type: ignore[type-arg]
    for fn in tools:
        server.add_tool(fn, annotations=ANNOTATIONS.get(fn.__name__))


def build_local_server() -> FastMCP:
    server = _Server("memoreei", instructions=INSTRUCTIONS, lifespan=_lifespan)
    _add_tools(server, LOCAL_TOOLS)
    return server


def build_network_server() -> FastMCP:
    # Every request needs a key, so the SDK's DNS-rebinding check (which it switches
    # on for loopback binds, allowing only localhost Host headers) adds nothing and
    # would reject clients addressing the server by LAN IP or hostname.
    server = _Server(
        "memoreei",
        instructions=INSTRUCTIONS,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    _add_tools(server, NETWORK_TOOLS)
    return server


# Said only to chatbots reaching memoreei from the internet (memoreei.public), where the
# usual reason for silence is a computer asleep or offline. Claude.ai otherwise calls it
# "server-not-responding" and suggests restarting a server the person doesn't have.
PUBLIC_NOTE = """
Memoreei runs on the person's own computer. If this connector stops answering, that \
computer is probably asleep or offline: say so, and suggest they wake it or check it is \
connected, rather than retrying or reinstalling anything.
"""


def build_public_server() -> FastMCP:
    """The network tools, for the public listener: the same surface as the LAN's."""
    server = _Server(
        "memoreei",
        instructions=INSTRUCTIONS + PUBLIC_NOTE,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    _add_tools(server, NETWORK_TOOLS)
    return server


def build_http_app(verify: "Verifier") -> Any:
    """The HTTP server: MCP at /mcp behind bearer keys, and the dashboard at /admin.

    It also runs the public listener when one is set up (memoreei.public.runtime),
    a separate, stricter front door for the internet.

    The dashboard has its own guard (memoreei.admin.auth) and never accepts API keys;
    everything else needs one. The background sync loop runs here, once per process,
    rather than per session.
    """
    from memoreei.admin.app import build_admin_app
    from memoreei.auth import BearerAuthMiddleware
    from memoreei.awake import stay_awake
    from memoreei.public.runtime import public_runtime
    from memoreei.service._systemd import bundle_root
    from memoreei.updates import update_checks

    app = build_network_server().streamable_http_app()
    inner_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a: Any) -> AsyncIterator[None]:
        # Only the Linux packages look for updates here; Memoreei.app does its own.
        # The public listener (and Memoreei Cloud) runs only when set up: see memoreei.public.
        from memoreei.admin import sso

        if sso.configured():  # set up in the config file: no password may be left beside it
            from memoreei.admin.account import account_store

            await sso.settle(await account_store())
        async with inner_lifespan(a), _auto_sync(), _warm_search(), _push_to_peers(), _read_attachments(), \
                update_checks(enabled=bundle_root() is not None), public_runtime(verify), stay_awake():
            yield

    app.router.lifespan_context = lifespan
    return _AdminDispatch(build_admin_app(), BearerAuthMiddleware(app, verify), peer_app())


def peer_app() -> Any:
    """/peer/*: other memoreeis pairing with this one and pushing to it (memoreei.peers)."""
    from memoreei.peers.http import PeerApp
    from memoreei.peers.push import pusher

    return PeerApp(_get_tools, on_push=pusher.kick)


class _AdminDispatch:
    """Send /admin to the dashboard, /peer to pairing and pushes, and everything else
    (lifespan included) to MCP."""

    def __init__(self, admin: Any, mcp_app: Any, peer: Any = None) -> None:
        self.admin = admin
        self.mcp_app = mcp_app
        self.peer = peer

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] == "http" and self.peer is not None and (path == "/peer" or path.startswith("/peer/")):
            await self.peer(scope, receive, send)
            return
        if scope["type"] == "http" and (path == "/admin" or path.startswith("/admin/")):
            if path == "/admin":
                from starlette.responses import RedirectResponse

                await RedirectResponse("/admin/", status_code=307)(scope, receive, send)
                return
            await self.admin({**scope, "root_path": scope.get("root_path", "") + "/admin"}, receive, send)
            return
        await self.mcp_app(scope, receive, send)


mcp = build_local_server()


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
