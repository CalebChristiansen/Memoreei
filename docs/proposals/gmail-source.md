# Proposal: Gmail as a source, several accounts at once

Status: **proposal, nothing built.** Written 2026-12-02. Google's rules quoted here were
read from Google's own pages that day; they change, so recheck them before building.
Claims about Apple Mail's and Thunderbird's files come from community sources and need
the prototype in step 1 to confirm them.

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
  verified. It keeps each message under `~/Library/Mail/V*/` as an `.emlx` file, with
  an SQLite index (`MailData/Envelope Index`). memoreei reads them. Memoreei.app
  already has Full Disk Access for iMessage, and `~/Library/Mail` needs the same.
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
| Where | `~/Library/Mail/V*/<account>/…/*.emlx`, `.partial.emlx` when attachments are split off (their text body stays in the file) | `profiles.ini` → profile → `ImapMail/<server>/`, mbox per folder (`[Gmail].sbd/All Mail`), or maildir. Flatpak and Snap profiles live elsewhere (`~/.var/app/org.mozilla.Thunderbird/`, `~/snap/thunderbird/`). | `imap.gmail.com`, `[Gmail]/All Mail`, read-only (`EXAMINE`) |
| New mail | The Envelope Index's row ids as a cursor, like iMessage's `chat.db` | Byte offset per mbox file (mbox only grows until compacted; a compaction triggers a rescan), or new files in maildir | `UID > last`, with `UIDVALIDITY` |
| Deleted mail | Gone from the index → marked in memoreei (`marks.py`) | Gone after a rescan → marked | Gone from All Mail's UID list → marked |
| Gmail labels | The mailboxes a message appears in | The folders it appears in | `X-GM-LABELS` |
| Opened how | Read-only, never written. The index is copied the way the WhatsApp and Signal readers do theirs. | Read-only | Read-only |

All three hand the same parsed message to one shared ingest. That way threads,
duplicates and labels come out the same whichever way the mail arrived.

- **One message, stored once.** Gmail shows a message in every label's folder, so a
  mail app may store it several times. memoreei keeps one copy per account, keyed by
  `Message-ID` (or a hash of the headers when there is none), and records the labels it
  was seen under.
- **Threads by headers, not by Gmail.** A thread is the root of `References` /
  `In-Reply-To`, the standard way mail clients thread. Local files don't carry Gmail's
  thread id, and other providers have none. IMAP uses the same rule, so an account
  moved from IMAP to Apple Mail keeps its threads.

## Several accounts in memoreei's model

- **Storage.** A `mail_accounts` table: `id`, `kind` (`apple_mail` / `thunderbird` /
  `imap`), `address`, `label` (defaults to the address; the user can call it "Work"),
  where it is (the mail app's account folder, or the IMAP host), `enabled`, a cursor,
  `last_synced_at` and `last_error`. It replaces `email_checkpoint`. The vault holds
  App Passwords only, one entry per account (`MAIL_PASSWORD:<id>`); the mail-app kinds
  have no secret at all.
- **Sources.** One per thread, `email:<address>:<thread key>`, where the key is a short
  hash of the thread's root `Message-ID`. `get_context` returns the thread without
  changes. `source_id` is the `Message-ID`.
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
- **Bulk mail.** Local files don't carry Gmail's Promotions or Social categories. The
  nearest signal is a `List-Unsubscribe` or `Precedence: bulk` header: see open
  decision C.
- **Size.** About 5–10 KB a message on disk (text, FTS, a 1.5 KB vector), plus 1.5 KB of
  RAM in the vector index (backlog #33).
  - A 100k-message mailbox adds roughly 0.5–1 GB to `memoreei.db` and about 150 MB of
    RAM.
  - It takes 1–2 hours to embed on the Intel Air, less on Apple silicon.
  - The status page should show progress ("12,400 of 58,000"), as backlog #14 and #25
    ask for every big source.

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
- **C. Bulk mail** (`List-Unsubscribe`). Index it like everything else, rank it lower,
  or skip it?
- **D. Removing an account.** Keep its mail (today's behaviour) with a "delete too" box,
  or delete by default?
- **E. Which accounts.** Only the ones the user ticks (recommended), or every account
  the mail app has?

## Rough build plan

1. **Prototype (throwaway, on this branch).**
   - **Needs:**
     - a Mac with Apple Mail and a test Gmail account Caleb picks;
     - a Linux desktop with Thunderbird and the same account.
   - **Checks:**
     - that `.emlx` / `.partial.emlx` hold the full text body;
     - how Gmail's labels and All Mail appear in each app's files;
     - how each app records an account's address;
     - whether Thunderbird keeps All Mail offline by default;
     - the Envelope Index as a cursor.
2. **Shared ingest.** Message parsing, threading by headers, quoted-text stripping, one
   copy per `Message-ID`, labels, attachment names, deletion marks. Tests use made-up
   mail only.
3. **Readers.** Apple Mail (`.emlx` + Envelope Index), Thunderbird (mbox and maildir,
   all three profile locations), IMAP (All Mail, App Password, resumable backfill).
4. **Storage.** `mail_accounts`, the vault entries, migration of `GMAIL_*` and of the old
   `email:` rows.
5. **Dashboard and app.** An Email tile listing the accounts found (tick, name, remove),
   "Add with an App Password", progress, and a staleness warning. Full Disk Access
   status on the Mac, as iMessage has. The Memoreei.app button opens it.
6. **Search.** The account-level `source` filter, account labels in results, roll-up in
   `list_sources`, account addresses as "me".
7. **Docs.** README, `docs/connectors.md`, CHANGELOG. Release as a minor version.

Steps 2–7 are roughly one to two weeks of focused work. The prototype is a day or two
once there is a test account on a Mac and on a Linux desktop.
