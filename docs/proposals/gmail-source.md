# Proposal: Gmail as a source, several accounts at once

Status: **direction chosen (decision A). Built on this branch: search weights, and the Apple Mail reader with its CLI.** Written 2026-12-02. Google's rules quoted here were
read from Google's own pages that day; they change, so recheck them before building.
Apple Mail's files were checked read-only on macOS 12, against about 37,000 real Gmail
messages in three accounts. Only counts and structure were read, no content; the
findings are in [What Apple Mail's files hold](#what-apple-mails-files-hold).
Thunderbird's claims still come from community sources and need the prototype.

## What exists today

`connectors/email_connector.py` reads Gmail over IMAP with an App Password. It covers
one account (`GMAIL_EMAIL` / `GMAIL_APP_PASSWORD`) and reads `INBOX` only, so nothing
you sent is in it. Each sync takes the 200 newest messages after the last UID it saw,
so older mail is never filled in. Every message goes into one source,
`email:<address>:INBOX`, so `get_context` returns mail that is merely near in time,
not the thread. The dashboard doesn't offer it.

## Recommendation

**Let a mail app do the Google part, and read what it keeps on disk.** This is how
memoreei already reads Signal Desktop, WhatsApp for Mac and iMessage.

- **On a Mac,** the user adds their Gmail accounts to **Apple Mail**, as many as they
  like. Apple Mail signs in with Apple's own Google client, which Google has already
  verified. It keeps each message under `~/Library/Mail/V*/` (`V9` on macOS 12) as an
  `.emlx` file, and memoreei reads those files. Memoreei.app already has Full Disk
  Access for iMessage; `~/Library/Mail` and `~/Library/Accounts` need the same.
- **On a Linux desktop,** the same with **Thunderbird**, which uses Mozilla's verified
  Google client. It keeps mail as mbox files (or maildir) in its profile, under
  `ImapMail/imap.gmail.com/`.
- **On a headless box,** or anywhere without a mail app: **IMAP with an App Password**,
  reading `[Gmail]/All Mail`. This is the existing connector, finished.

**Consequences:**

- **No Memoreei Google client at all.** No Google Cloud project, no "Google hasn't
  verified this app" screen, no 100-user cap, no verification, no yearly security
  assessment.
- **Several accounts come free.** The mail app manages them; memoreei lists the
  accounts it finds, and the user ticks the ones to read.
- **Other providers come free too:** iCloud, Outlook, Fastmail, whatever the mail app
  is signed in to.
- **It is literally "the same logic that email clients use":** the email client does it.

Each account is a row in a new `mail_accounts` table. Each email **thread** is a source,
so context is the thread. Each account can be filtered, labelled and removed on its own.

## Why not memoreei's own Google sign-in

The first draft of this proposal recommended that: IMAP with XOAUTH2 through a shared
Memoreei OAuth client. Google's rules make it costly for an open-source, self-hosted
app. From Google's pages, 2026-12-02:

- **Scopes.** Every Gmail scope that reads mail is **restricted**, `gmail.readonly`
  and `gmail.metadata` included. IMAP over OAuth accepts only `https://mail.google.com/`,
  so the consent screen asks for full access, delete included.
- **Verification.** Restricted scopes need verification unless an exception applies.
  The **personal-use** exception covers apps "used by only a few users, all of whom
  are known personally to you", and still has a user cap.
- **The unverified-app cap.** An unverified app shows a warning screen and may take
  **100 new users in total**, for the project's whole lifetime.
- **Testing status.** In Testing, refresh tokens **expire after 7 days**.
- **The yearly assessment.** Apps that reach the data "from or through a third-party
  server" also need **CASA**, a paid assessment by an authorized lab, **every 12
  months**. Published AL1 prices are about $500–$1,500 a year, before the work of
  passing it.
- **Desktop clients.** They are public clients: PKCE and a loopback redirect. The
  device-code flow allows **no Gmail scopes**, and the copy-the-code flow is gone, so a
  headless box needs a paste-back workaround.
- **The Gmail API** would allow read-only consent, but its quota (6,000 units a minute
  per user; 60 for a full `messages.get`) means about 100 messages a minute. A 100k
  mailbox would take around 17 hours.

All of that is avoided by letting Apple Mail or Thunderbird hold the Google grant. It
comes back only if **Memoreei Cloud's hosted tier** wants a Gmail source: a hosted
tenant has no mail app beside it, and it is plainly a server, so it would need its own
verified client and CASA. That's a separate decision for when the hosted tier asks
for it.

## App Passwords, for headless boxes

From Google's help page, 2026-12-02:

- **Still offered,** with no end date, but "not recommended".
- **Needs 2-Step Verification.** Not available to work or school accounts, to Advanced
  Protection, or to accounts whose 2-Step Verification is security keys only.
- **Revoked when the account password changes.**

The password goes in the vault. A work account on a headless box has no path in this
proposal. If that's ever needed, XOAUTH2 with the user's **own** Google Cloud client
(each project serves one person, so there's no cap and no assessment) slots into the
same IMAP reader.

## How each kind is read

| | Apple Mail (Mac) | Thunderbird (Linux desktop) | IMAP + App Password (anywhere) |
|---|---|---|---|
| Where | `~/Library/Mail/V*/<account uuid>/[Gmail].mbox/All Mail.mbox/…/*.emlx`, `.partial.emlx` when attachments are split off (their text body stays in the file) | `profiles.ini` → profile → `ImapMail/<server>/`, mbox per folder (`[Gmail].sbd/All Mail`), or maildir. Flatpak and Snap profiles live elsewhere (`~/.var/app/org.mozilla.Thunderbird/`, `~/snap/thunderbird/`). | `imap.gmail.com`, `[Gmail]/All Mail`, read-only (`EXAMINE`) |
| New mail | A directory scan against the files already read (a scan of about 40k files takes well under a second). The Envelope Index can't be relied on, because Mail rebuilds it. | Byte offset per mbox file (mbox only grows until compacted; a compaction triggers a rescan), or new files in maildir | `UID > last`, with `UIDVALIDITY` |
| Deleted mail | The file is gone → marked in memoreei (`marks.py`) | Gone after a rescan → marked | Gone from All Mail's UID list → marked |
| Gmail labels | `gmail-label-ids` in each file's trailing plist, when present | The folders it appears in | `X-GM-LABELS` |
| Opened how | Read-only, never written | Read-only | Read-only |

All three hand the same parsed message to one shared ingest. That way threads,
duplicates and labels come out the same whichever way the mail arrived.

- **One message, stored once.** memoreei keeps one copy per account, keyed by
  `Message-ID` (or a hash of the headers when there is none). Apple Mail already stores
  Gmail mail once, in All Mail. Thunderbird may store a message in each label's folder;
  the prototype checks.
- **Threads: each reader uses what its app already knows.**
  - Apple Mail: its own `conversation-id`, on every message.
  - IMAP: Gmail's `X-GM-THRID`.
  - Thunderbird: the root of `References` / `In-Reply-To`, as Thunderbird itself does.

  Headers alone thread poorly: only 5–8% of the messages checked carry them. Moving an
  account from one reader to another re-keys its threads.

## What Apple Mail's files hold

Checked on macOS 12, 2026-12-02. About 37,000 messages in three Gmail accounts, with 600
sampled from each account for bodies and headers. The check read counts and structure
only.

- **Gmail mail is stored once.** Each Gmail account's folder has
  `[Gmail]/All Mail`, plus small Drafts, Spam and Trash folders. There is no separate
  copy per label. Under 1% of `Message-ID`s appear twice.
- **The text is there.** About 97% of sampled messages had a non-empty text or HTML
  body. The rest are likely image-only or calendar mail.
  - A third to two-thirds of messages are `.partial.emlx`: their attachments are stored
    beside them, and the body text stays in the file.
- **The trailing plist carries:**
  - `remote-id` (the IMAP UID);
  - `conversation-id` (Mail's thread);
  - `date-received` and `flags`;
  - `gmail-label-ids`, on 10–30% of messages. These are ids, not names; mapping them to
    names is still open.
- **Every message has a `Message-ID`.** Only 5–8% have `References` or `In-Reply-To`.
- **Bulk mail is the majority.** 52–60% of messages carry `List-Unsubscribe`.
- **Finding each account's address.** The account folder's UUID is an account id in
  `~/Library/Accounts/Accounts4.sqlite`. That row (type IMAP) has a parent Google account
  whose username is the Gmail address. It matched for all three accounts.
- **The Envelope Index can be missing.** While Mail was syncing a newly signed-in
  account, `MailData/Envelope Index` didn't exist, only `Envelope Index..tmp.*` files
  being rebuilt. The reader takes messages from the `.emlx` files, never from the
  index.
- **Once rebuilt, the index helps.** Read from a copy, and only as an extra:
  - **Progress.** It listed about 61,000 messages while about 37,500 had files: Mail
    downloads bodies after headers, and one account was still filling in. "Mail has
    downloaded 37,500 of 61,000" is the honest progress line.
  - **Label names.** `labels` maps each message to the label mailboxes it's in, and
    `mailboxes.url` names them.
  - **Apple's "automated" flag.** `messages.automated_conversation` marks 36% of
    messages, a second bulk-mail signal beside `List-Unsubscribe`. `List-Id` is on 25%.

  When the index is missing or mid-rebuild, the reader carries on without these.

### The reader, dry-run on the same Mac

Later the same day, the reader built on this branch (`connectors/mail`) ran read-only over
the same store. It stored nothing and printed counts only.

- **It found the three Gmail accounts by address.** By then Mail had about 52,000
  message files.
- **It parsed all but 48.** Those 48 had no subject, body or attachment, and there were
  no read errors.
- **Duplicates** were a few dozen.
- **Bulk** was 52–59% of each account's mail.
- **Threads:** nearly every message is its own thread (36,600 threads for 39,000
  messages).
- **Bodies:** the median after cutting quotes is 1,600–2,500 characters.
- **Speed:** parsing took about 7½ minutes on the Intel Air, about 7,000 messages a
  minute. That's far faster than embedding (about 1,000 a minute), so a first sync of
  this size is an hour or so of embedding.

## Several accounts in memoreei's model

- **Storage.** A `mail_accounts` table: `id`, `kind` (`apple_mail` / `thunderbird` /
  `imap`), `address`, `label` (defaults to the address; the user can call it "Work"),
  where it is (the mail app's account folder, or the IMAP host), `enabled`, a cursor,
  `last_synced_at` and `last_error`. It replaces `email_checkpoint`. The vault holds
  App Passwords only, one entry per account (`MAIL_PASSWORD:<id>`); the mail-app kinds
  have no secret at all.
- **Sources.** One per thread, `email:<address>:<thread key>`, where the key is the
  reader's thread id (see above). `get_context` returns the thread without changes.
  `source_id` is the `Message-ID`.
- **Keeping accounts apart.**
  - A result says "Email · Work (you@gmail.com)".
  - The `source` filter takes `email` for all mail, `email:<address>` for one account,
    or a whole source for one thread. `Filter` already matches prefixes for platforms,
    so this is small.
  - `list_sources` and the dashboard roll threads up to one line per account; thousands
    of threads mustn't each get a row.
- **"Me."** Every enabled account's address joins the owner's identities, so mail it
  sent reads as "me" in `participant` searches.
- **Adding one.** The dashboard's Email tile lists the accounts found in Apple Mail or
  Thunderbird. The user ticks one, optionally names it, and it syncs. "Add with an App
  Password" covers the rest. Memoreei.app's Sources button opens the same page, so the
  Mac and Linux do the same thing.
- **Removing one.** Remove deletes the row and any vault entry; nothing is touched in
  the mail app. Its mail stays searchable, as with every source today, unless the user
  ticks "delete its mail too". That delete reaches paired memoreeis as deletes.
- **The existing single account.** `GMAIL_EMAIL` becomes one `imap` row at startup. Its
  old `email:<address>:INBOX` rows are re-keyed when the first sync meets the same
  `Message-ID`, so nothing is stored twice.

## What to index

- **Everything the mail app holds for the ticked accounts,** All Mail and Sent included.
  Spam, Trash and Drafts are skipped. The mail app decides how far back that goes; IMAP
  backfills newest first, resumably, under about 2 GB a day (Google's IMAP limit is
  2,500 MB a day per account).
- **Per message:**
  - subject (as `summary`);
  - from, to and cc: names as `participants`, addresses in metadata;
  - the date;
  - the plain-text body, or the HTML stripped to text;
  - labels;
  - attachment names, types and sizes, not their contents.
- **Quoted replies are stripped** (`On … wrote:` and `>` blocks); otherwise every reply
  repeats the whole thread. The 4,000-character cap stays.
- **Bulk mail.** Local files don't carry Gmail's Promotions or Social categories.
  - A message is marked `"bulk": true` in its metadata when it has a
    `List-Unsubscribe` or `Precedence: bulk` header, or when Apple Mail calls it
    automated.
  - That's more than half of real mail. Whether it's stored is a setting; how it ranks is the `bulk` search weight (below).
- **Size.** About 5–10 KB a message on disk (text, FTS, a 1.5 KB vector), plus 1.5 KB of
  RAM in the vector index (backlog #33).
  - A 100k-message mailbox adds roughly 0.5–1 GB to `memoreei.db` and about 150 MB of
    RAM.
  - It takes 1–2 hours to embed on the Intel Air, less on Apple silicon.
  - The status page should show progress ("12,400 of 58,000"), as backlog #14 and #25
    ask for every big source.

## Settings and search weights

What Caleb said, 2026-12-02:

- "lets make this all modifiable through settings. but default to ranking email lower
  slightly"
- "the weight should be set per search request for the mcp"
- "the owner shouldn't modify that, the mcp api is where that gets set."

So there are two parts. **What gets stored** is the owner's choice, in settings. **How
results are ranked** is the agent's choice, in each search request, with defaults built
into memoreei.

### Search weights: per request, in the MCP API

**What exists today.** memoreei's only exclusion is what goes to a paired memoreei
(`memoreei sources exclude`). Search can be narrowed to one source, but nothing
ranks a source lower or leaves one out.

**Per request, not per session.**

- **Why not stateful.** MCP tool calls are meant to stand alone. memoreei's HTTP MCP
  servers already run with `stateless_http=True`, so there's no session to keep a
  weight in.
- **The deeper reason.** A weight set in one conversation would silently change what
  another conversation, or another chatbot, gets back, with nothing in either request
  to say why.
- **What an agent does instead.** One that always wants mail ranked higher passes the
  same argument each time.

**The argument.** `search_memoreei` takes `weights`, on both the local and the network
server:

```python
weights: Annotated[dict[str, float] | None, Field(
    description="Rank kinds of source up or down for this search only. Keys are a kind "
                "('email'), an account ('email:<address>') or one source; the most "
                "specific key wins. 'bulk' weighs newsletters and other bulk mail. "
                "1 is normal, 0 leaves it out, up to 2. Defaults: email 0.95, "
                "bulk 0.75, everything else 1. Example: {'email': 1} ranks mail like chats.")] = None
```

**How weights work:**

- **Ranking.** A weight multiplies a result's fused score (the RRF score in
  `search/hybrid.py`). Keys the request leaves out keep memoreei's defaults.
- **The defaults** are memoreei's code constants, written in the tool's description so
  the agent can see them. Nothing the owner sets changes them.
- **Email defaults to 0.95.** With RRF's k=60, an email that is the best match by both
  keyword and meaning scores about the same as a chat message that ranks about fourth
  by both. It still comes first when nothing else matches well. It was 0.9 at first, but
  on the Mac's test install that moved two well-matched emails from 3rd and 4th to 9th
  and 10th among sample chats, about six places; 0.95 moves them about three (Caleb,
  2026-12-03, choosing "Soften to 0.95").
- **`bulk`** applies to messages marked `"bulk": true`, multiplied with their source's
  weight. Its default is **0.75**, so bulk mail ranks at about 0.71 overall (Caleb,
  2026-12-02, choosing "Lower (0.75)").
- **0 leaves the source out.** It joins the search filter before ranking, so it takes no
  candidate slots.
- **The result shows what was used.** `weights_applied` lists the weights in force, so
  an agent that sees mail at 0.95 can ask again with `{'email': 1}`.

### Settings: what gets stored, per email account

These live in `mail_accounts`, and an account's row in the dashboard is where they're
shown:

| Setting | Choices | Default |
|---|---|---|
| Read this account | on / off | on once ticked |
| Bulk mail | index / don't index | index |
| Drafts | index / skip | skip |
| Labels to skip | a list, from the account's label names | none |

Spam and Trash are never read.

- **Turning bulk back on** re-reads the mail app's files, so nothing is lost by turning
  it off first.
- **Turning it off** deletes stored bulk mail, after a confirm that says how many
  messages.
- **Ranking isn't here.** Indexed mail is ranked by each request's weights.

Everything is in the database, so the Mac and Linux behave the same, headless boxes
included.

## Risks

- **Formats nobody documents.** Apple's and Mozilla's storage can change with an
  update; memoreei lives with the same risk for Signal and WhatsApp. Each reader fails
  loudly ("Apple Mail's files changed, update memoreei"), never silently.
- **The mail app has to keep running.** Apple Mail and Thunderbird only fetch while
  they're open. The dashboard says when an account's newest mail looks stale.
- **Thunderbird may not keep everything.** It may keep only folders it has synced or
  opened, depending on its "Synchronization & Storage" settings. Community threads
  disagree, so the prototype checks; the dashboard may need to tell users which setting
  to turn on.
- **Linux mail apps other than Thunderbird** (Evolution, Geary) aren't covered at first.

## Open decisions for Caleb

- **A. The direction.** Decided. Caleb, 2026-12-02: "okay, yeah let's support both".
  That means mail app files on desktops and an App Password over IMAP elsewhere,
  with no Memoreei Google client.
- **B. Linux mail apps.** Thunderbird only at first, or Evolution as well?
- **C. The `bulk` weight's default.** Decided: 0.75.
- **D. Removing an account.** Keep its mail (today's behaviour) with a "delete too" box,
  or delete by default?
- **E. Which accounts.** Only the ones the user ticks (recommended), or every account
  the mail app has?

## Rough build plan

1. **Prototype (throwaway, on this branch).**
   - **The Mac half is done.** See
     [What Apple Mail's files hold](#what-apple-mails-files-hold).
   - **Left:** a Linux desktop with Thunderbird and a Gmail account Caleb picks. It
     checks:
     - whether Thunderbird keeps All Mail offline by default;
     - whether it stores a message once or once per label;
     - how it records an account's address.
   - **Also left:** mapping `gmail-label-ids` to label names on the Mac.
2. **Shared ingest.** Message parsing, quoted-text stripping, one copy per `Message-ID`,
   labels, attachment names, deletion marks. Tests use made-up mail only.
3. **Readers.** Apple Mail (`.emlx` and their plists, account addresses from
   `Accounts4.sqlite`), Thunderbird (mbox and maildir, all three profile locations),
   IMAP (All Mail, App Password, resumable backfill). Each supplies its own thread id.
4. **Storage.** `mail_accounts`, the vault entries, migration of `GMAIL_*` and of the old
   `email:` rows.
5. **Dashboard and app.** An Email tile listing the accounts found (tick, name, remove),
   "Add with an App Password", progress, and a staleness warning. Full Disk Access
   status on the Mac, as iMessage has. The Memoreei.app button opens it.
   - **Done for Apple Mail:** Email is a row in the Sources page's Accounts list, like
     iMessage, WhatsApp and Signal (Caleb, 2026-12-03: "email should appear like any
     other app. signal, whatsapp, imessage"). Its page, `/admin/sources/email`, shows
     Full Disk Access, lists the accounts read and the ones Mail has, adds one, names
     it, turns bulk and drafts on or off, and removes it: keeping its mail, or deleting
     it after a confirm (decision D stays open; keeping is the quiet button).
     Memoreei.app has no menu item of its own for it, as the other apps don't.
   - **Left:** "Add with an App Password", progress, the staleness warning, and
     Thunderbird's accounts in the same list.
6. **Search.**
   - the account-level `source` filter;
   - account labels in results;
   - roll-up in `list_sources`;
   - account addresses as "me";
   - the per-request `weights` argument on `search_memoreei`: multiplying in
     `hybrid.py`, 0 folded into `Filter`, defaults in code and in the tool's
     description, and `weights_applied` in the result.

   The weights are built on this branch, ahead of the rest: `search/weights.py`,
   with tests in `tests/test_weights.py`. The `bulk` key waits for a connector that
   marks bulk mail.
7. **Docs.** README, `docs/connectors.md`, CHANGELOG. Release as a minor version.

Steps 2–7 are roughly one to two weeks of focused work. The rest of the prototype is
about a day once Thunderbird is set up on a Linux desktop.
