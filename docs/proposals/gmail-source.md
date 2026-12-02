# Proposal: Gmail as a source, several accounts at once

Status: **proposal, nothing built.** Written 2026-12-02. Google's rules quoted here were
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
  - That's more than half of real mail. What happens to it is a setting (below).
- **Size.** About 5–10 KB a message on disk (text, FTS, a 1.5 KB vector), plus 1.5 KB of
  RAM in the vector index (backlog #33).
  - A 100k-message mailbox adds roughly 0.5–1 GB to `memoreei.db` and about 150 MB of
    RAM.
  - It takes 1–2 hours to embed on the Intel Air, less on Apple silicon.
  - The status page should show progress ("12,400 of 58,000"), as backlog #14 and #25
    ask for every big source.

## Settings

Caleb, 2026-12-02: "lets make this all modifiable through settings. but default to
ranking email lower slightly".

**What memoreei can exclude today.** Only what goes to a paired memoreei
(`memoreei sources exclude`, and the dashboard's pairing ticks). Search can be
narrowed to one source by the agent, but nothing hides a source from search, and
nothing ranks one lower. So the settings below are new. Apart from the email-only
choices, they're written for every source, not only mail.

**One setting for ranking and hiding: search weights.**

- **The setting.** `MEMOREEI_SEARCH_WEIGHTS` in `config.env`, read live (`live_setting`)
  so changes need no restart. It's a list of `prefix=weight` pairs:

  ```
  MEMOREEI_SEARCH_WEIGHTS=email=0.9,email:old-job@example.com=0
  ```

- **Prefixes.** A prefix is a kind (`email`), an account (`email:<address>`) or any
  whole source, and the longest matching prefix wins. The same scheme works for chats
  (`whatsapp:<group>=0.8`).
- **What a weight does.** It multiplies a result's fused score (the RRF score in
  `search/hybrid.py`).
  - **1** is normal and the default for everything.
  - **Email defaults to 0.9: "slightly lower".** With RRF's k=60, an email that is the
    best match by both keyword and meaning scores about the same as a chat message
    that ranks about eighth by both. It still comes first when nothing else matches
    well.
  - **0 hides.** A hidden source is removed by the search filter before ranking, so it
    takes no candidate slots. An agent asking for it by name gets an empty result with
    a note saying it's hidden in settings. The owner's setting outranks the agent.
- **Scope.** Weights are local to the memoreei they're set on. Pairings keep their
  own, separate exclusions.

**Per search request.** Caleb, 2026-12-02: "the weight should be set per search request
for the mcp".

- **A new parameter.** `search_memoreei` takes a `weights` argument, with the same keys
  as the setting:

  ```python
  weights: Annotated[dict[str, float] | None, Field(
      description="Rank kinds of source up or down for this search only: "
                  "{'email': 0.5} puts mail lower, {'email': 1.5} higher, "
                  "{'whatsapp:<group>': 0} leaves that chat out. Keys are a kind, an "
                  "account ('email:<address>') or a source; the most specific wins. "
                  "Unset keys keep the owner's settings (email is 0.9 unless changed). "
                  "0 to 2.")] = None
  ```

  It's on both MCP servers, the local one and the network one, since both offer
  search.
- **How it combines with the setting.** For the keys a request names, the request's
  weight replaces the setting's. Every other key keeps the setting. With no `weights`,
  search behaves exactly as the settings say, so the setting is the default and each
  request can change it.
- **Hidden stays hidden.** A source the owner set to 0 can't be brought back by a
  request: the request's weight for it is ignored. An agent can lower or leave
  out what the owner allows, never widen it.
- **The result says what was used.** `weights_applied` lists the weights in force, so
  an agent can see that email was at 0.9 and ask again with `{'email': 1}` when it
  wants mail.

**Email-only settings,** per account, in `mail_accounts` (an account row is where the
dashboard shows them):

| Setting | Choices | Default |
|---|---|---|
| Read this account | on / off | on once ticked |
| Bulk mail | index like other mail / rank lower / don't index | open decision C |
| Bulk weight, when "rank lower" | 0–1, multiplied with the email weight | 0.75 suggested |
| Drafts | index / skip | skip |
| Labels to skip | a list, from the account's label names | none |

Spam and Trash are never read.

- **Turning bulk from "don't index" to the others** re-reads the mail app's files, so
  nothing is lost by choosing "don't index" first.
- **Turning it to "don't index"** deletes stored bulk mail, after a confirm that says
  how many messages.

**In the dashboard.** The Sources page gets:

- a **Search ranking** control on each kind and each account: Normal, Lower, Much lower
  or Hidden, that is 1, 0.9, 0.6 or 0, with a number field for anything else;
- the email settings above on each email account;
- the same as `memoreei settings search-weights` on the command line.

Everything is in `config.env` or the database, so the Mac and Linux behave the same,
headless boxes included.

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

- **A. The direction.** Mail app files on desktops, an App Password over IMAP elsewhere,
  and no Memoreei Google client. Is that it?
- **B. Linux mail apps.** Thunderbird only at first, or Evolution as well?
- **C. Bulk mail's default.** "Default to ranking email lower slightly" sets email
  to 0.9. Was that meant for all email, or for bulk mail? If it was all email, should
  bulk mail by default be indexed like the rest of email (0.9), ranked lower still
  (0.9 × 0.75), or not indexed?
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
6. **Search.** The account-level `source` filter, account labels in results, roll-up in
   `list_sources`, account addresses as "me". `MEMOREEI_SEARCH_WEIGHTS` (multiplying in
   `hybrid.py`, 0 folded into `Filter`), with its dashboard and CLI controls, and the
   per-request `weights` argument on `search_memoreei`, with `weights_applied` in the
   result. This piece
   is useful on its own and could ship first.
7. **Docs.** README, `docs/connectors.md`, CHANGELOG. Release as a minor version.

Steps 2–7 are roughly one to two weeks of focused work. The rest of the prototype is
about a day once Thunderbird is set up on a Linux desktop.
