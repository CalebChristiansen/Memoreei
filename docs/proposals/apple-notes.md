# Proposal: Apple Notes as a source

Status: **reading built** (`connectors/notes_connector.py`, `sync_notes`, the dashboard's
Apple Notes source), **writing not.** Written 2026-12-15 from public sources (the parsers
linked below, and Apple's scripting dictionary). Tested against a fixture built to the
schema those parsers read, **not yet against a real `NoteStore.sqlite`**: the first run
on a current Mac is the real check. Columns that moved between releases (the creation
date, the account) are looked up or avoided rather than assumed.

Asked for by a Mac user who wants a chatbot to read their notes alongside their
messages, and asked whether it could keep a note up to date as well. Reading is the
proposal. Writing is sketched at the end and deliberately left unbuilt.

## Recommendation

**Read Notes' own database, the way memoreei already reads Messages and WhatsApp.**
Notes keeps every note from every account it syncs (iCloud and "On My Mac") in one
SQLite file:

```
~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite
```

Memoreei.app already holds Full Disk Access for iMessage and WhatsApp, and that grant
covers this Group Container too, so the user switches nothing new on. Open it
read-only (`mode=ro`, with the `-wal` beside it, as `whatsapp/chatstorage.py` does),
and return errors as a dict when it is missing or refused.

Notes kept in a Gmail or other IMAP account are not in this file: they live as mail in
the account's `Notes` folder, and the Apple Mail reader already sees them.

**Why not AppleScript for reading.** `tell application "Notes"` works and gives HTML
bodies, but it launches Notes, needs a second permission (Automation), takes seconds
per hundred notes, and can't see modification history or which notes were deleted. The
database answers all of that in one query.

## What the database holds

From the open-source parsers that read it
([apple_cloud_notes_parser](https://github.com/threeplanetssoftware/apple_cloud_notes_parser),
which covers iOS 9 to 26, and [apple-notes-parser](https://pypi.org/project/apple-notes-parser/)):

- `ZICCLOUDSYNCINGOBJECT` is one table for notes, folders, accounts and attachments,
  told apart by which columns are set. A note row carries its title (`ZTITLE1`), folder
  (`ZFOLDER`), account, created and modified dates (Apple epoch, seconds since 2001),
  a stable `ZIDENTIFIER` (UUID), `ZISPASSWORDPROTECTED`, and `ZMARKEDFORDELETION`.
  Folder rows have `ZTITLE2` and `ZFOLDERTYPE` (1 is Recently Deleted).
- `ZICNOTEDATA.ZDATA` holds the body: **gzip, then a protobuf**. The plain text is at
  field path 2 → 3 → 2 (document → note → text). Formatting runs, checklists, tables
  and attachments sit in other fields beside it.
- Locked notes are encrypted with the note's own password. Without it there is only
  the title. Memoreei skips their bodies and says how many it skipped.

The protobuf needs no new dependency: reading one length-delimited string three levels
down is a thirty-line wire-format walker. Tables and checklists can come later.

## How notes become memories

A note isn't a message. It is one long document that changes in place, so:

- **One source per folder:** `notes:<account>/<folder path>`, shown as "Notes".
- **Long notes are cut into chunks** at headings and blank lines, around 1,500
  characters each, because the embedder only reads the first few hundred words of an
  item. `source_id` is `<ZIDENTIFIER>@<version>#<n>`; each chunk's content starts with the
  note's title so a hit on chunk 7 still says which note it is. `get_context` on a
  chunk returns its neighbours, which are the rest of the note.
- **`ts` is the note's modification date**, so a recent edit ranks as recent.
- **Edits:** no checkpoint. The version in each chunk's id is the note's modification
  time (plus its folder and locked flag), so each sync lists the notes, compares
  versions with what is stored, and re-reads only the ones that changed: their new
  chunks are inserted and the old version's deleted. A note moved between folders
  follows the same road.
- **Deletions** follow `memoreei.marks`: a note moved to Recently Deleted, or gone
  from the file, is marked "deleted in Notes", and deleted here instead when
  `MEMOREEI_MIRROR_DELETIONS` names `notes`.
- `participants` is `["me"]` (shared notes don't record who typed what in a way worth
  trusting).

## Work (done)

1. `connectors/notes_connector.py`: open read-only, query notes modified since the
   checkpoint, gunzip and walk the protobuf, chunk, insert or update. Tests use a
   small fixture database built with the same schema and a hand-made body blob.
2. `sync_notes` in `LOCAL_TOOLS`, and Notes in `sync_everything`, so the
   network `sync` picks it up with no new network tool.
3. `catalog.py` entry (`NOTES_DB_PATH`, defaulting to the path above), and Notes in
   `DASHBOARD_CONNECTORS` on macOS.
4. A docs line in `connectors.md`, and the Full Disk Access wording in the Mac app's
   setup window mentioning Notes.

Still to do: run it once on a real Mac (macOS 15 or 26) and fix whatever the schema
says differently.

## Writing notes: what it would take, not built

The wish behind the question: a chatbot reads memoreei and keeps a "caving" note
current. Three things stand in the way, on purpose:

- **Never write `NoteStore.sqlite`.** Notes and iCloud sync own it; a row written
  behind their back is at best ignored and at worst corrupts the store.
- **The only safe road is Notes itself,** through AppleScript or Shortcuts:
  `tell application "Notes" to make new note at folder "Caving" with properties
  {name: "Caving", body: "<html>…"}`, or `set body of note id "…"` to replace one.
  That needs a new permission (Automation → Notes) for Memoreei.app, and `body` is
  replaced whole, so an "append" is read, add, write back, and loses formatting Notes'
  HTML can't round-trip (checklists, drawings, tables).
- **It changes what the network surface is.** Today a chatbot over the network gets
  read tools and one argument-free refresh; "nothing here takes a path, a token or new
  content." A write tool there means a chatbot, or anything that reaches it, can put
  words in the user's notes.

If it is wanted later, the narrowest version is a local-only tool that appends to
**one note the user picked in the dashboard**, off by default, with the network
copy behind its own switch. Until then, a chatbot that runs on the same Mac can pair
memoreei (read) with a separate Apple Notes MCP server that does the writing, such as
[apple-notes-mcp](https://github.com/sweetrb/apple-notes-mcp), and the user decides
which tools that chatbot may call.
