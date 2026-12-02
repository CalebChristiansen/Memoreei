# Proposal: Gmail as a source, several accounts at once

Status: **proposal, nothing built.** Written 2026-12-02. Google's rules quoted here were
read from Google's own pages that day; they change, so recheck them before building.

## What exists today

`connectors/email_connector.py` reads Gmail over IMAP with an App Password. It is one
account (`GMAIL_EMAIL` / `GMAIL_APP_PASSWORD`). It reads `INBOX` only, so nothing you
sent is in it. Each sync takes the 200 newest messages after the last UID it saw, so older
mail is never filled in. It stores every message under one source,
`email:<address>:INBOX`, which means `get_context` returns mail that is merely near in
time, not the thread. The dashboard doesn't offer it (`DASHBOARD_CONNECTORS`).

## Recommendation in one paragraph

Do what desktop mail clients do. memoreei talks **IMAP to `imap.gmail.com`** and reads
**`[Gmail]/All Mail`** with Gmail's IMAP extensions (`X-GM-MSGID`, `X-GM-THRID`,
`X-GM-LABELS`, `X-GM-RAW`). It signs in with **OAuth (XOAUTH2)** the way Thunderbird does,
or with an **App Password** where the user would rather. Both sign-ins feed the same
connector. Each Gmail account is its own row in a new `mail_accounts` table, and its
token sits in the existing encrypted vault. Each **thread** is a source
(`gmail:<address>:<thread id>`), so context is the thread, and every account can be
filtered, labelled and removed on its own. For the first testers, use one shared
**Memoreei OAuth client**, published but unverified, so it works under Google's
"personal use" exception. Keep App Passwords as the path that needs nothing from Google
Cloud, and let anyone use their own client.

## 1. How email clients do it: IMAP + XOAUTH2 against the Gmail API

| | IMAP with XOAUTH2 (Thunderbird, Apple Mail) | Gmail API |
|---|---|---|
| Scope Google requires | `https://mail.google.com/` only. Google's XOAUTH2 page names no other scope for IMAP. The consent screen asks for full access, delete included, even though memoreei only opens mailboxes read-only (`EXAMINE`). | `gmail.readonly` ("view your email messages and settings"). Narrower. |
| Scope class | Restricted | Restricted (every `gmail.*` read scope is, `gmail.metadata` included) |
| Several accounts | One connection and one token per account; nothing shared. | Same: one token per account. |
| First sync speed | No per-request quota. The limit is **2,500 MB a day downloaded per account**. Fetching headers and text parts only (`BODYSTRUCTURE` then `BODY.PEEK[n]`), never attachment bytes, keeps 100k messages at roughly 1–2 GB. Embedding is the bottleneck: about 1,000 messages a minute on the Intel Air (backlog #14). | **6,000 quota units a minute per user.** `messages.get` costs 60 units with `format=full`/`raw` and 20 with `metadata`. That's about **100 full messages a minute**, so 100k messages take around 17 hours. |
| Incremental sync | `UIDVALIDITY` + `UIDNEXT` on All Mail: new mail is `UID > last`. Deletions: All Mail's UID list (`UID SEARCH ALL`, a list of integers) compared with what's stored. Label changes: re-fetch `X-GM-LABELS` for a recent window, or use `CONDSTORE`/`MODSEQ` if Gmail advertises it after login. It isn't in the pre-login capability list; the prototype checks this. `IDLE` exists if push is ever wanted. | `history.list` from a `historyId` (2 units) returns adds, deletes and label changes. History is kept "typically at least a week"; an older `historyId` gets a 404 and a full resync. |
| Labels against folders | Labels show up as folders. All Mail holds every message once; `X-GM-LABELS` lists its labels. Spam and Trash aren't in All Mail. | `labelIds` on each message. |
| Threads | `X-GM-THRID`, the same id as the web UI and the API. | `threadId`. |
| Attachments | `BODYSTRUCTURE` gives names, types and sizes without downloading anything. | `attachmentId`; `attachments.get` costs 20 units. |
| Other providers | The same code reads iCloud, Fastmail and Yahoo (App Passwords) and Outlook.com (XOAUTH2). | Gmail only. |
| Libraries | `imaplib` is in the standard library. | `httpx` (or google-api-python-client), batches of up to 100 (50 advised). |

**Why IMAP:** first syncs are many times faster under Google's current quotas. One code
path serves OAuth and App Passwords, and later serves other mail providers. It is also
what you meant by "the same logic that email clients use".

**What IMAP costs:** the OAuth consent screen says memoreei could read, send and delete
all mail. The Gmail API could ask for read-only. That's the main trade-off: see open
decision A.

## 2. The OAuth client problem

Facts from Google's pages (2026-12-02):

- **Restricted scopes need verification**, unless an exception applies. One exception is
  **personal use**: "you are the only user of your app or … used by only a few users,
  all of whom are known personally to you". A user cap still applies.
- **The security assessment (CASA)** applies to apps that can reach the data "from or
  through a third-party server". It is **repeated every 12 months**, by a paid,
  authorized assessor. Google's page has no explicit exemption for apps whose data stays
  on the user's device. A self-hosted memoreei arguably passes nothing through a server
  Memoreei runs, but Google decides at review. A **hosted Memoreei Cloud tenant** would
  plainly count as a server.
- **Unverified apps** with restricted scopes show a "Google hasn't verified this app"
  screen before consent. They are capped at **100 new users in total**; Google's
  "Manage app audience" help page says that cap covers the project's whole lifetime and
  can't be reset.
- **Testing status:** 100 listed test users, and **refresh tokens expire after 7 days**.
  The "In production" status has no such expiry. Google's pages don't say outright
  whether an unverified production app's tokens are long-lived. Other projects rely on
  it, but treat it as unconfirmed until a token outlives a week.
- **Desktop ("installed") clients** are public: Google says their secret "cannot" be
  kept confidential. They must use PKCE and a **loopback redirect**
  (`http://127.0.0.1:<port>`). The copy-the-code **out-of-band flow is gone**, and the
  **device-code flow (for TVs) allows no Gmail scopes**.
- Other limits: **100 refresh tokens per Google account per client**, after which the
  oldest is silently dropped. A token unused for 6 months dies. Changing the account
  password revokes tokens that have Gmail scopes.

| | Shared Memoreei client | Each user's own Google Cloud client | App Password over IMAP |
|---|---|---|---|
| Setup for the user | Click "Sign in with Google", then "Advanced → Go to Memoreei" past the unverified screen, then Allow. About 4 clicks. | About 15 minutes in Google Cloud Console: project, consent screen, set it to In production, Desktop client, paste the id and secret into memoreei. Hard for someone non-technical. | Turn on 2-Step Verification if it's off, open myaccount.google.com/apppasswords, copy 16 characters into memoreei. |
| Who it can't serve | Anyone, once 100 people in total have used it. Workspace accounts whose admin blocks unverified apps. | No one. | Work or school accounts, Advanced Protection, and accounts whose 2-Step Verification is security keys only. |
| Verification / CASA | Not needed under the personal-use exception. Needed to go past 100 users: verification (privacy policy, verified domain, demo video, Limited Use) and probably CASA every year. | Never: each project serves one person. | None. |
| 7-day expiry | Avoided by publishing the client to In production (to be confirmed). | Same, as long as the user publishes it rather than leaving it in Testing. | Doesn't apply. Revoked when the account password changes. |
| Risks | The client id ships in an open-source app, so anyone can reuse it and use up the 100-user cap. | Setup friction. | Google calls App Passwords "not recommended", though it announces no end date. One more secret for the user to manage. |
| Needs from Caleb | A Google Cloud project and an OAuth client. | Nothing. | Nothing. |

**Least friction for a small group of known testers:** the shared client, unverified
and In production. Each tester clicks through one warning. App Passwords cost Caleb
nothing and work today, so they're the bridge until the client exists, and the fallback
after.

**At scale:** either (a) verify the shared client and pass CASA every year, with costs
and process to price at the time; (b) send self-hosters to their own client, with a
written walkthrough; or (c) both. A hosted tier would need (a) regardless.

To keep the client id and secret out of the repo, inject them at build time into the
Mac and Linux packages. Source installs then use their own client or an App Password.
A desktop client's secret isn't really secret, but this follows the repo rule anyway.

## 3. Several accounts in memoreei's model

- **Storage:** a new `mail_accounts` table: `id`, `address`, `label` (defaults to the
  address; the user can call it "Work"), `auth` (`oauth` / `app_password`), `client`
  (`memoreei` / `own`), and sync state (`uidvalidity`, `last_uid`, `oldest_uid_done`,
  `bytes_today`, `last_synced_at`, `last_error`). It replaces `email_checkpoint`. The
  setting-per-variable shape of `catalog.CONNECTORS` doesn't fit a list, so Gmail gets
  an "accounts" kind in the dashboard, as Signal got `connect`.
- **Sources:** each thread is a source, `gmail:<address>:<X-GM-THRID>`, like a chat
  elsewhere. `get_context` then returns the thread unchanged. `source_id` is
  `X-GM-MSGID`, which is unique in the account and survives label moves.
- **Keeping accounts apart:** a result says "Gmail · Work" (the label). The `source`
  filter learns one more level: `gmail` is every account, `gmail:<address>` is one
  account, and the full source is one thread. `Filter` already does prefix matches for
  platforms, so this is small. `list_sources` and the dashboard roll threads up to one
  line per account; thousands of threads mustn't each get a row.
- **"Me":** each account's address joins the owner's identities, so mail it sent reads
  as "me" in `participant` searches.
- **Removing one:** Remove on the account revokes the token at Google
  (`oauth2.googleapis.com/revoke`), then deletes its vault entry and its row. Its mail
  stays searchable, as with every other source today, unless the user ticks "delete its
  mail too". That delete reaches paired memoreeis as deletes.
- **The existing single account** (`GMAIL_EMAIL`) becomes one row with
  `auth=app_password` at startup. Its old `email:<address>:INBOX` rows are re-keyed when
  the first All Mail sync meets the same `Message-ID`, so nothing is stored twice.

## 4. Token storage

Use **the vault** (`storage/vault.py`, the `secrets` table in the encrypted
`memoreei.db`). One entry per account, `GMAIL_TOKEN:<account id>`, holds the refresh
token or the App Password. Access tokens live in memory for their hour.

Why not the OS keychain or a file beside `memoreei.key`: the vault already works the
same on the Mac, on a Linux desktop and on a headless box. Its protection is the
database key's, wherever that lives: the keyring, `memoreei.key` or `MEMOREEI_DB_KEY`.
The Mac Keychain is avoided until the app has a Developer ID (see `storage/key.py`). A
separate token file would be one more secret to protect and back up. The vault also
travels with the database when someone moves to a new machine or leaves the hosted
tier.

**Signing in without a desktop.** The device-code flow can't be used for Gmail, so:

1. **Dashboard, the usual way:** "Sign in with Google" redirects to
   `http://127.0.0.1:<dashboard port>/admin/sources/gmail/callback`, with PKCE and a
   one-time `state`. On a headless box reached through `ssh -L`, the browser follows
   that redirect into the tunnel, so it works there too. The callback authenticates by
   its `state`, not the session cookie: a dashboard opened as `localhost` doesn't send
   its cookie to `127.0.0.1`. Whether Google accepts a path on a loopback redirect is a
   prototype check. If it doesn't, a tiny listener on a random port serves `/`.
2. **Paste the address back:** when the dashboard is reached over the LAN or the public
   listener, Google's redirect goes to the browser's own `127.0.0.1` and fails to load.
   The page then asks the user to paste that address bar URL into memoreei. That is still
   the loopback flow, completed by hand; rclone and gcloud do the same.
3. **CLI:** `memoreei gmail add` prints the URL and waits for the pasted address. It is
   the same code as 2.
4. **App Password:** a form field. It works anywhere.

Linux desktop, Linux headless and the Mac all go through the dashboard. Memoreei.app's
Sources button opens the same page, so every flow is the same on both systems.

## 5. What to index

- **Read `[Gmail]/All Mail`**, which includes Sent and excludes Spam and Trash. Mail
  moved to Trash leaves All Mail, so Gmail can join `marks.APPS`: "deleted in Gmail on
  …", or mirrored under `MEMOREEI_MIRROR_DELETIONS`.
- **Each message is stored with:** subject (as `summary`); from, to and cc (names as
  `participants`, addresses in metadata); date; the plain-text body, or HTML stripped
  to text; labels; thread id; and attachment names, types and sizes (names only, not
  contents).
- **Strip quoted replies** (`On … wrote:` and `>` blocks). Otherwise every reply repeats
  the thread and crowds the results. Keep the existing 4,000-character cap.
- **Skip by default:** Spam and Trash (already absent from All Mail), and **Promotions**
  (`X-GM-RAW "-category:promotions"`), often half a mailbox and rarely searched for.
  Social, Updates and Forums are open decision C: Updates holds receipts, which people
  do search for.
- **Backfill newest first**, so this year's mail is searchable within minutes. Then work
  backwards, resuming across restarts and staying under about 2 GB a day per account.
  The status page shows "12,400 of 58,000"; this is backlog #14 and #25, which every
  big source needs anyway.
- **Size:** about 5–10 KB a message on disk (text, FTS, a 1.5 KB vector), plus 1.5 KB
  of RAM for the vector index (backlog #33). A 100k-message mailbox adds roughly 0.5–1 GB
  to `memoreei.db` and about 150 MB of RAM. It takes 1–2 hours to embed on the Intel
  Air, less on Apple silicon. Each later sync takes seconds.

## Alternatives considered

- **The Gmail API with `gmail.readonly`.** Narrower consent and cleaner incremental sync,
  but about 17 hours for a 100k first sync under today's quota, and Gmail only. It
  remains the choice if the consent wording matters more than speed (decision A).
- **A Google Takeout `.mbox` upload** (the dashboard's "upload" kind). It needs no OAuth
  and has no quota, and it backfills a whole mailbox at once. But it is a snapshot, a
  Takeout takes hours to days to arrive, and nothing stays current. It could complement
  IMAP for very large mailboxes, or serve as a generic mbox import later.
- **An OAuth broker on memoreei.com** (a web client with the secret held server-side).
  It would show no "unverified" wording once verified, but it puts Memoreei's server in
  the token path, which guarantees CASA. Not worth it while self-hosting is the norm.

## Open decisions for Caleb

- **A. IMAP's full-access consent, or the API's read-only consent?** IMAP is
  recommended for speed, App Passwords and other providers. The API reads better on the
  consent screen.
- **B. Create a shared Memoreei Google Cloud project and OAuth client now?** It needs
  your go-ahead and your account. Until then, testers can use App Passwords.
- **C. Which mail to skip by default:** Promotions only, or Social, Updates and Forums
  too?
- **D. How far back to go:** everything (recommended, newest first), or a limit such as
  5 years.
- **E. Removing an account:** keep its mail (today's behaviour for every source) with a
  "delete too" box, or delete by default?
- **F. The shared client id:** baked into the packaged apps only (recommended, keeps the
  repo clean), or in the source too?
- **G. Is it worth verification and CASA past 100 users, or should self-hosters bring
  their own client?** Not needed until the cap is near.

## Rough build plan

1. **Prototype (throwaway, on this branch).** Needs a test Gmail account Caleb picks, and
   either an App Password or a client he creates. It checks: XOAUTH2 login; `CONDSTORE`
   in the post-login capabilities; Google accepting a path on the loopback redirect;
   text-only fetch sizes on a real mailbox. Leave a refresh token from an unverified
   In-production client unused for 8 days to confirm it doesn't expire.
2. **Storage:** `mail_accounts`, vault entries, migration of `GMAIL_*` and of the old
   `email:` rows.
3. **Connector:** All Mail, `X-GM-*`, text-only fetch, quoted-text stripping, newest-first
   resumable backfill with a daily byte budget, incremental sync, deletion marks. Tests
   against a fake IMAP server, with no real mail in fixtures.
4. **Sign-in:** the App Password form; OAuth with loopback, paste-back and
   `memoreei gmail add`; revoke on remove.
5. **Dashboard and app:** a Gmail tile with an account list (add, rename, remove),
   progress, and the Memoreei.app button.
6. **Search:** the account-level `source` filter, account labels in results, roll-up in
   `list_sources`, the account addresses as "me".
7. **Docs:** README, `docs/connectors.md`, CHANGELOG. Release as a minor version.

Steps 2–7 are roughly one to two weeks of focused work. Step 1 is a day once there is a
test account.
