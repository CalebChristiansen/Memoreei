# Memoreei Architecture

## Overview

Memoreei is an MCP (Model Context Protocol) server that aggregates personal messages from multiple platforms into a single searchable database. It exposes every tool over stdio to a client on the same machine, and a key-protected, read-only subset over Streamable HTTP (`memoreei serve --http`, `/mcp`) to clients elsewhere.

```
┌─────────────────┐  stdio / HTTP  ┌──────────────────────────────┐
│   Claude Code   │ ◄────────────► │     MCP Server (FastMCP)     │
│  Claude Desktop │                │     src/memoreei/server.py   │
└─────────────────┘                └──────────────┬───────────────┘
                                                  │
                          ┌───────────────────────┼────────────────────────┐
                          │                       │                        │
               ┌──────────▼──────────┐ ┌──────────▼──────────┐  ┌────────▼────────┐
               │   Hybrid Search     │ │   Connectors         │  │    CLI          │
               │  search/hybrid.py   │ │  connectors/         │  │   cli.py        │
               └──────────┬──────────┘ └──────────┬──────────┘  └─────────────────┘
                          │                       │
               ┌──────────▼───────────────────────▼──────────┐
               │              Storage Layer                    │
               │          storage/database.py                  │
               │    SQLite + FTS5 (keyword) + float32 blobs   │
               │    encrypted by SQLCipher: storage/key.py    │
               └──────────────────────────────────────────────┘
```

## Hybrid Search

Search combines two ranking methods fused via Reciprocal Rank Fusion (RRF).

### BM25 (Keyword Search)

SQLite's FTS5 virtual table provides BM25 ranking over message `content` and `summary` fields. A trigger-based sync keeps the FTS index in lockstep with the `memories` table.

### Vector Search

Each memory is embedded using one of two providers:
- **FastEmbed** (default) — `BAAI/bge-small-en-v1.5`, runs locally via ONNX, 384-dimensional
- **OpenAI** — `text-embedding-3-small`, 1536-dimensional, requires `OPENAI_API_KEY`

Embeddings are stored as raw float32 binary blobs. At query time, cosine similarity is computed in Python with numpy.

FastEmbed's cost is set in `search/embeddings.py`, for the smallest machine memoreei runs
on (a 4 GB, 4-core Mac). The model works on a batch at its longest text's length, and its
working memory grows with batch size × length², which onnxruntime keeps afterwards. So
`_batches` cuts texts into runs of about four long emails' worth (`BATCH_CHARS`) or 64
short messages (`BATCH_MAX`), about 130 MB whatever comes in, where a fixed 256 took over
2 GB on long mail. A text is cut at 4,000 characters (`MAX_CHARS`); the model reads only
the first 512 tokens anyway. It uses half the cores (`MEMOREEI_EMBED_THREADS` to change
that). Neither changes a vector.

### RRF Fusion

```
score(id) = Σ  1 / (60 + rank_i)
```

Both rankers return `max(limit * 3, 30)` candidates. Each result gets a score that sums its reciprocal ranks across the two rankers. Items appearing in both sets get naturally boosted. The constant `k=60` is the standard from the original RRF paper.

The fused score is then multiplied by the request's weight for the result's source (`search/weights.py`): the longest matching key among the request's `weights` and the defaults (email 0.95, everything else 1), times the `bulk` weight (0.75 by default) for a message marked `"bulk": true`. At 0.95, an email that is best by both rankers scores about the same as a chat message fourth by both. A source at 0 is a filter (below), so it takes no candidate slots; bulk mail at 0 is dropped after fusion from a pool twice the usual size, since the vector matrix keeps no bulk flag. Weights come from each request and nothing keeps them: the HTTP servers are stateless.

Filters (`participant`, `source`, `after`, `before`) narrow both rankers before they rank: a `WHERE` clause inside the FTS query, and a row mask over the in-memory vector matrix, which keeps each row's sender, sender's number, time and group flag beside its embedding for the purpose. `search/people.py` builds both from one resolved filter, so they agree.

A `participant` is resolved first (`search/people.py`, `Directory`): a number or address is normalized and matched against iMessage handles and the `sender_phone` WhatsApp and Signal store; a name, or part of one, matches stored sender names and contact names, and contacts add that person's numbers. Only shared identifiers link one app's sender to another's. `participant_scope` then adds the person's one-to-one chats (`conversation`) or every chat they wrote in (`any_chat`).

## Database Schema

The database is a SQLCipher file: every page is AES-256 on disk, opened with a raw
256-bit key (`PRAGMA key = "x'…'"`, so no key derivation at each open). Every connection
comes from `storage/key.py` (`connect`, and `connect_async` for aiosqlite), which finds
the key (`MEMOREEI_DB_KEY`, `memoreei.key` beside the database, or the desktop keyring)
and converts a plain database from an earlier memoreei on its first open
(`sqlcipher_export` into a copy, checked, swapped in). FTS5 and the embedding blobs work
unchanged.

### Core Table

```sql
CREATE TABLE memories (
    id          TEXT PRIMARY KEY,   -- ULID
    source      TEXT NOT NULL,      -- "discord", "imessage:+1…", "manual"
    source_id   TEXT,               -- platform message ID (dedup key)
    content     TEXT NOT NULL,      -- full message text
    summary     TEXT,               -- optional short summary
    participants TEXT,              -- JSON array ["Zezima", "Hans"]
    ts          INTEGER NOT NULL,   -- unix timestamp (message time)
    ingested_at INTEGER NOT NULL,   -- when added to DB
    metadata    TEXT,               -- JSON object (custom fields per source)
    embedding   BLOB                -- float32 vector as numpy tobytes()
);
```

Deduplication is enforced by a unique index on `(source, source_id)` for rows where `source_id IS NOT NULL`. This means syncing the same source twice is safe — existing messages are skipped.

### FTS5 Index

```sql
CREATE VIRTUAL TABLE memories_fts USING fts5(
    content, summary,
    content=memories,
    content_rowid=rowid
);
```

Three triggers (`INSERT`, `DELETE`, `UPDATE`) keep `memories_fts` current.

### Connector Checkpoints

Each connector has its own checkpoint table tracking the last successfully synced position:

| Table | Key | Checkpoint value |
|-------|-----|-----------------|
| `discord_checkpoint` | `channel_id` | last Discord message snowflake ID |
| `telegram_checkpoint` | `chat_id` | last Telegram update ID |
| `matrix_checkpoint` | `room_id` | pagination token (`prev_batch`) |
| `slack_checkpoint` | `channel_id` | last message timestamp |
| `email_checkpoint` | `"email:folder"` | last IMAP UID |
| `imessage_checkpoint` | `chat.rowid` | last `message.rowid` |
| `whatsapp_checkpoint` | reader (`chatstorage:<path>`) | last `ZWAMESSAGE.Z_PK`, read or skipped |
| `signal_checkpoint` | `"signal-desktop"` | last `messages.rowid`, read or skipped |

Signal also keeps `signal_seen`: each message read so far and how long it was then, so a
later reaction, edit or deletion brings its memoreei up to date. Lengths only, never content.

On the next sync, the connector fetches only messages newer than its checkpoint.

Email (`connectors/mail/`) has accounts instead: `mail_accounts` holds each one (its app,
address, the mail app's folder for it, bulk and drafts settings, last sync and error), and
`mail_seen` each message file read from it, so a sync reads only new files and notices
vanished ones. A big mailbox's walk takes minutes, so `sync_account` stores as it walks,
a hundred new files at a time, and `PROGRESS` shows the dashboard which account is being
read. Nothing the dashboard shows walks a mailbox: an account's count is an indexed range
query on `memories.source`.

### Secrets

`secrets` (`storage/vault.py`): name, value, updated_at. Connector tokens and passwords
(the catalog's secret rows, and `OPENAI_API_KEY`), saved by the dashboard and `memoreei
setup`, and moved in from `config.env` when found there at startup. They reach the
connectors as environment variables at load; real environment variables win.

### The dashboard's account

`admin/account.py` keeps one account, with an optional password: `admin_account` (one
row: the scrypt hash, the authenticator's TOTP secret and the last time step used, and
the "from anywhere" switch), `admin_recovery_codes` (hashes, each good once),
`admin_sessions` (`link` sessions from one-time links, valid only on the computer, and
`password` sessions), `admin_browsers` (browsers that have signed in before, which skip
the limit on everyone's failed sign-ins) and `admin_signins` (90 days). Sessions from
before `admin_sessions`, in `admin_tokens`, count as `link`. Who may reach the dashboard
from where is in `admin/auth.py`: the LAN listener and the public listener each have
their own guard, and nothing through the public one is ever "on the computer".

memoreei's own OAuth sign-in for chatbots keeps its tables (`oauth_*`) the same way, in
`oauth/store.py`; both stores share the row helpers in `storage/rows.py`.

## Connector Architecture

All connectors implement `BaseConnector`:

```python
class BaseConnector(ABC):
    name: str = "unknown"

    @abstractmethod
    async def sync(self, **kwargs) -> SyncResult:
        """Run incremental sync. Returns SyncResult(synced, source, errors)."""

    @classmethod
    @abstractmethod
    def is_configured(cls) -> bool:
        """Return True if required env vars/files are present."""
```

A connector's `sync()` method:
1. Reads its checkpoint from the database
2. Fetches messages from the platform API since that checkpoint
3. Converts them to `MemoryItem` objects (with `source_id` set for dedup)
4. Calls the embedder in batches
5. Bulk-inserts into the database (upsert on conflict)
6. Updates the checkpoint

The connector registry in `connectors/__init__.py` maps connector names to classes and supports lazy instantiation.

## MCP Tool Flow

```
Claude calls search_memoreei("what did Zezima say about the meeting")
        │
        ▼
server.py: _get_tools() → lazy-init Database + HybridSearch
        │
        ▼
memory_tools.py: search()
        │
        ├── db.search_fts(query, limit=30)      → BM25 ranked list
        ├── embedder.embed([query])              → query vector
        └── db.search_vector(vector, limit=30)  → cosine ranked list
        │
        ▼
hybrid.py: RRF fusion → top 10 results
        │
        ▼
Returns {results: [{id, date, platform, chat, group, sender, content, source}],
         people?: [{name, identifiers}], note?: "…"}
```

Tools are registered on the `FastMCP` instance at module load time and dispatched via stdio JSON-RPC.
