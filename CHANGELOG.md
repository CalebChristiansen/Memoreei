# Changelog

All notable changes to Memoreei will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Attachments, kept and searchable.** A **Keep attachments** checkbox beside each source
  on the Sources page (iMessage, WhatsApp, Signal, Email), and one for every source, or
  `memoreei attachments on <source|all>`. Photos, videos, voice notes and files are kept
  in the encrypted database (up to `MEMOREEI_ATTACHMENTS_MAX_MB`, 100 MB, a file), and
  their words become messages in their chat: text in photos and scans by the system's
  own OCR (Vision on macOS, Windows OCR, Tesseract on Linux), speech in videos and voice
  notes by Whisper on this computer (`MEMOREEI_TRANSCRIBE_MODEL`, `base`), and the text
  of PDFs and Office, OpenDocument, Pages and text files. A source's history is read too,
  newest first, in the background. Signal Desktop's encrypted attachment files are
  decrypted with their own keys. `memoreei attachments` shows progress; `read`, `retry`
  and `save` do what they say. Apple Notes' attachments aren't read yet.

## [0.5.5] - 2026-12-16

Apple Notes, read on the Mac.

### Added
- **Apple Notes as a source (macOS).** Memoreei reads every note in iCloud and On My Mac
  from Notes' own database, read-only, with the Full Disk Access it already has. One
  source per folder; long notes in parts that each start with the title. Edited notes
  replace their old text, notes moved between folders follow, and notes sent to Recently
  Deleted are marked "deleted in Apple Notes" (or deleted here too with
  `MEMOREEI_MIRROR_DELETIONS=notes`). Locked notes give only their title. Set up under
  **Sources → Apple Notes** in the dashboard, or `memoreei sync notes`. Memoreei never
  writes to Notes.

## [0.5.4] - 2026-12-13

Memoreei for Windows: an installer, a tray app, and Gmail and Signal on Windows.

### Added
- **Memoreei for Windows.** `Memoreei-Setup-x64.exe` installs per user, with no
  administrator prompt: a tray app that runs the server (with its own Python and the
  search model, like the Mac app), Start at login, a welcome window before Windows
  Firewall asks about *Memoreei Server*, notifications when a chatbot asks to connect,
  *Update to X…*, and an uninstaller that asks before deleting data. Built and
  smoke-tested on Windows in CI, and attached to each release.
- **Gmail with an App Password, several accounts at once.** The Email page has **Add a
  Gmail account** on every computer: memoreei signs in read-only and reads All Mail, with
  Gmail's threads and labels, newest first. It is how Windows reads Gmail. Also
  `memoreei mail add <address> --app-password`.
- **Signal on Windows.** Signal Desktop's key is unsealed with DPAPI, as Signal sealed it.

### Fixed
- **Windows:** the Cloud card no longer crashes the dashboard (a date format Windows
  lacks); checking whether a process is alive no longer sends it Ctrl+C; the server
  shuts down cleanly when asked rather than being ended; `memoreei open` opens the
  browser; data lives in `%LOCALAPPDATA%\Memoreei` (a pip install's `~\.memoreei` is
  pointed out on the dashboard, and never moved); stay awake works.

## [0.5.3] - 2026-12-06

Reading a big mailbox for the first time no longer freezes the Mac, and the Email page
answers at once while it goes on.

### Fixed
- **Reading a big mailbox no longer freezes the Mac.** Long emails were turned into search
  vectors a hundred at a time, which took over 2 GB of memory and kept it: on a 4 GB Mac,
  everything else went to swap. Texts now go in batches sized by their length (four long
  emails, or 64 chat messages), about 130 MB however long, and no slower. Only the first
  4,000 characters are read for that, which is more than the model uses.
- **Memoreei leaves half the cores free while it reads.** Making search vectors uses half
  of them (`MEMOREEI_EMBED_THREADS` to change it), so a first sync doesn't take the
  computer over.
- **The Email page answers at once, however big the mailboxes.** It counted every
  message file of every Apple Mail account to show "N messages so far", on every load
  and twice per **Read it**: minutes with big mailboxes. It no longer counts them.
- **Read it, Save, Stop reading and Remove say they're working** ("Starting…",
  "Saving…") the moment they're pressed, and pressing again does nothing until the
  answer comes.
- **An email account is stored as it's read.** Mail is stored a batch at a time as the
  walk through Mail's folders finds it, rather than after walking all of them, and the
  account's line counts what's stored, every few seconds, until it's done. An account
  added while a sync runs is read straight after it, not at the next round.
- **Memoreei.app opens the dashboard once after an upgrade**, not two or three times.

## [0.5.2] - 2026-12-03

Email accounts, read from Apple Mail several at once and set up on the dashboard like
iMessage; each search can rank kinds of source up or down.

### Added
- **Searches can rank kinds of source up or down.** `search_memoreei` takes `weights`,
  for that request only: `{"email": 1}` ranks mail like chats, `{"email:<address>": 0}`
  leaves one account out. Keys are a kind, an account or chat, or one source, the most
  specific winning; `bulk` weighs newsletters and other bulk mail. The result's
  `weights_applied` says what was used.

- **Email accounts, read from Apple Mail, several at once.** `memoreei mail` lists the
  accounts Apple Mail has on this Mac and `memoreei mail add <address>` reads one: the
  mail Mail has already downloaded, so memoreei never signs in to Google. Each thread is
  one chat, named by its subject; quoted replies are cut, attachments listed by name,
  Spam, Trash and Drafts left out. Bulk mail is marked and ranks lower
  (`--no-bulk` leaves it out); mail Mail no longer has is marked deleted. Needs Full
  Disk Access, which Memoreei.app has.

- **Email in the dashboard, beside iMessage, WhatsApp and Signal.** Sources lists Email
  on a Mac; its page shows Full Disk Access, the accounts memoreei reads (how many
  messages, when last read, the last error) and the ones Apple Mail has that it could,
  each with **Read it**. Per account: a name, bulk mail and drafts on or off (leaving
  bulk out asks before deleting the bulk mail already kept), **Stop reading** (its mail
  stays) and **Remove** (its mail is deleted, after asking). An email account on its own
  now counts as a source on the Status page, so **Sync now** works.

### Changed
- **Email ranks a little below chats by default** (weight 0.95), and mail marked as bulk
  lower still (0.75 on top). An email that is the best match still comes first when
  nothing else matches as well. `{"email": 1, "bulk": 1}` restores the old order.
- **Results call email "Email"**, not "Gmail": accounts from any provider share the
  `email:` kind.

### Fixed
- **Tick boxes in the dashboard's fold-out forms** (Other memoreeis' **What goes**) were
  drawn as wide text fields; they're tick boxes again.

## [0.5.1] - 2026-12-01

Memoreei.app's first start asks one thing at a time and shows what to click; the
dashboard's amber bubbles are readable in dark mode.

### Fixed
- **The dashboard's amber bubbles are readable in dark mode.** Their quiet buttons (the
  password offer's **Skip**) were amber on amber and their captions grey on amber; both
  now take the bubble's dark ink, in either theme.
- **Memoreei.app's first start asks one thing at a time.** After an install or an
  upgrade, its Full Disk Access window and macOS's firewall prompt ("accept incoming
  connections?") arrived together. Now the server listens on this Mac only, which the
  firewall doesn't ask about, until the Full Disk Access window is done with (by the
  grant or **Not Now**). Then, once per new server build, a Memoreei window ("Let your
  agents reach Memoreei") says to allow it when macOS asks; on **Continue** the server
  restarts on `MEMOREEI_HOST` (every address, by default), and the window waits until
  macOS's question is answered. The dashboard opens after that. Memoreei Cloud works
  throughout; other machines reach the server once setup is over.
- **Granting Full Disk Access no longer talks over macOS.** Switching Memoreei on makes
  System Settings offer to **Quit & Reopen** it; the setup window used to jump in front
  of that with "Continue". It now stays behind and says to click **Quit & Reopen**, and
  the reopened Memoreei finishes setup (the firewall, Start at Login, the dashboard)
  instead of skipping it. **Continue** is still there for **Later**.
- **The setup windows show what to click.** Full Disk Access is three numbered pictures
  (macOS's lock, the Memoreei icon to drag, its ticked box) with a few words each,
  instead of paragraphs; every setup window is the same size.

## [0.5.0] - 2026-11-29

Use memoreei from Claude.ai, ChatGPT and agents, through Memoreei Cloud or your own
address; an encrypted database; another memoreei as a source; what the chat apps delete,
kept and marked; and the dashboard by SSO. Tried as rc2 to rc5, and rc5 ran on a real
Mac with about 160,000 messages. Since rc5, one change:

### Changed
- **Memoreei Cloud is the real one.** `memoreei cloud connect` and the dashboard's
  Connections card enroll with `https://auth.memoreei.com` (and so its tunnel and
  `account.memoreei.com`), not the development service every release candidate used.
  `MEMOREEI_CLOUD_URL` still points a memoreei elsewhere. A computer already connected
  keeps the service it enrolled with until it's disconnected and connected again.

## [0.5.0rc5] - 2026-11-22

### Added
- **The `LICENSE` file.** memoreei has always been MIT, as `pyproject.toml` and the README
  said; the file itself was missing.

### Fixed
- **A new key's setup names an address the server really answers on.** A server
  listening on loopback only (`--host 127.0.0.1`) gave `http://<LAN address>:3679/mcp`,
  which nothing could reach; it now gives `http://localhost:3679/mcp`. A server bound to
  one address names that address, and only one listening on all of them lists the LAN
  addresses. The same in the dashboard, `memoreei key create` and `memoreei service
  install`; the first two also follow a server started with `--port`.
- **Claude Desktop isn't an app on this computer**, as far as memoreei is concerned: its
  custom connectors are reached from Anthropic's servers, so it needs an address, as
  Claude.ai does. Connections no longer lists it beside Claude Code for a key, and says
  where it belongs.
- **Claude.ai's and ChatGPT's steps** on the Memoreei Cloud card follow their current
  menus: Plugins → Add → Add custom connector, and Plugins → Add → Add custom MCP server.
- **The README's forwarded-port example** forwards external 443 and leaves the port out
  of the address. Claude.ai doesn't connect to a URL that names another port.

## [0.5.0rc4] - 2026-11-21

### Added
- **Sign in to the dashboard by SSO.** An OpenID Connect provider (Okta, Entra, Google,
  Authentik, WorkOS and the like) in place of the password and 2FA: one or the other.
  `memoreei admin sso set --issuer … --client-id … --allow you@example.com`, or the
  `MEMOREEI_SSO_*` settings in `config.env`. The authorization code flow with PKCE, the ID
  token checked against the issuer's keys, and only the emails (verified) or subjects
  allowed get in. The one-time link still works on the computer, and "from anywhere"
  still decides whether the dashboard answers elsewhere. The Security page shows it, and
  turns it off on the computer.

### Changed
- Chatbots and agents that registered themselves (DCR) and never got a grant are
  forgotten after a day. Some agents (Hermes's device flow) register afresh at every
  sign-in, so they piled up.

### Fixed
- `memoreei search` shows what the chat app did to a message ("deleted in Signal on
  2026-11-09"), as chatbots' results already did.
- The redirect URIs that SSO lists (`memoreei admin sso set`, the Security page) name the
  host and port the server really runs on, so a server started with `--host`/`--port`
  no longer lists addresses it doesn't answer at.

## [0.5.0rc3] - 2026-11-09

### Changed
- **Disappearing messages are kept, and so is what the app deletes, marked.** Signal's
  disappearing messages were never stored; now they are, and a message unsent, deleted
  or expired in Signal, iMessage, WhatsApp or Matrix stays in memoreei with a mark that
  results show ("deleted in Signal on 2026-11-09", "unsent in iMessage", "expired in
  WhatsApp") and that goes with every copy sent to another memoreei. The Status page
  counts them. A message marked by an earlier version (Signal's "deleted": true) reads as
  deleted.

### Added
- `MEMOREEI_MIRROR_DELETIONS` (`signal,whatsapp`, or `all`) follows an app's deletions
  instead: memoreei deletes its copy, and every memoreei it sends to does too. Off by
  default; read at each sync, no restart needed.
- iMessage: unsends (macOS 13+) and messages deleted on any of your devices. WhatsApp:
  "delete for everyone", "delete for me", and expiry where the database records the timer.
  Matrix: redactions.

### Fixed
- The Connections card no longer thanks you for supporting memoreei while it says the
  payment failed or the computer is disconnected for an overdue payment.
- `memoreei sources invite`, the dashboard's invitations and `memoreei admin-url` name
  the port the server really listens on, not `MEMOREEI_PORT`, when it was started with
  `serve --port`.

## [0.5.0rc2] - 2026-11-09

### Fixed
- The stay-awake switch's caption sits under its title.
- The macOS app builds on GitHub's `macos-15` runners; `macos-14` is gone, which stopped
  0.5.0rc1 before anything was published.

## [0.5.0rc1] - 2026-11-09 [YANKED]

Never published: the macOS build couldn't start. Everything below is in 0.5.0rc2.

### Added
- **Stay awake while plugged in**, so Claude.ai and ChatGPT can reach this computer.
  A switch on the Connections page (or `memoreei stay-awake on`), off by default, and
  only in effect while something outside the computer can reach memoreei: Memoreei
  Cloud, or your own address. On a Mac it's `caffeinate -s`, which macOS honours only on
  AC power; on Linux, `systemd-inhibit` while on mains power (a computer with no battery
  always is). Either way it ends with memoreei. On battery the computer sleeps as usual,
  and closing a laptop's lid still sleeps it. `memoreei cloud status` says whether it's
  holding.
- **Connections… in Memoreei.app's menu** opens the dashboard's Connections page:
  Memoreei Cloud, your own address, and every chatbot and key. `memoreei admin-url
  --page connections` gives the same link.
- **Another memoreei as a source.** One memoreei sends its messages, with their
  embeddings, to another: a laptop to a home server, say, or to Memoreei Cloud. Pair them
  with *Add another memoreei* / *Send to another memoreei* under Sources, or `memoreei
  sources invite` on the receiver and `memoreei sources add-to <address>` on the sender,
  comparing a code shown on both and approving on the sender. It sends after every sync
  and once a minute, catches up after sleep and backs off while the other is away. Its key
  can push and nothing else. Everything goes unless unticked; unticking deletes it there.
  Each message now carries an origin (the memoreei that first read it, and its id there),
  so chains and two-way pairs hold each message once, and deletes made in memoreei
  follow every copy. Search results and `list_sources` say which memoreei a copy came
  through. The database gains the origin columns on its first start (a quick, one-time
  update).
- **The Memoreei Cloud card shows how your account stands**: "Trial: 9 days left",
  "Payment failed: update your card", "Disconnected: payment overdue" and the like, with
  **Manage billing**, which opens your account's billing page (after you sign in there).
  memoreei asks Memoreei Cloud only when it already talks to it: on connecting, when the
  tunnel starts and once a day while it runs, after renewing its certificate, and when the
  relay cuts it off for an unpaid account or lets it back; never because a page is open.
  `memoreei cloud status` says it too. While the account is cut off, chatbots on this
  computer are told why in memoreei's instructions, and the tunnel keeps trying, so paying
  reconnects it within a minute. The offer says "14-day free trial"; prices are shown only
  at checkout.
- **Use memoreei from Claude.ai, ChatGPT and agents.** A second front door for the
  internet, the public listener: `/mcp`, its OAuth metadata and memoreei's own sign-in
  only, sign-in tokens or `mem_` keys, rate limits on failed attempts, and an access log
  of every call on the dashboard's new Connections page. Off unless you turn it on; the LAN
  listener is unchanged.
- **memoreei signs chatbots in itself, and you approve each one on the computer.** A
  chatbot or agent asking to connect shows a short code and waits; you approve that code
  in the dashboard (every page shows a note while one waits), with `memoreei chatbots
  approve CODE`, or from a desktop notification. `memoreei chatbots list | deny |
  remove`, and **Remove** on the Connections page, which cuts a chatbot off at once. Claude.ai
  and ChatGPT register by client metadata document, other apps by dynamic registration,
  and agents without a browser by device code (RFC 8628). Access tokens last ten minutes;
  refresh tokens are signed by memoreei, replaced on every use, and an old one coming
  back cancels that chatbot's sign-in. Nothing outside your computer can mint a token for
  your memoreei.
- **Memoreei Cloud**, optional: `memoreei cloud connect | status | disconnect`, or the
  Connections page. Enrolls the computer by device code, gets a certificate for its hostname
  with a key made here, renews it, and holds a tunnel to the relay, which carries TLS it
  can't open. Nothing contacts Memoreei Cloud until you connect; the offer on the Connections
  page and at the end of `memoreei setup` hides with `MEMOREEI_CLOUD_OFFER=0`.
- **Or your own:** `MEMOREEI_PUBLIC_PORT` and `MEMOREEI_PUBLIC_MCP_URL` put the public
  listener, and memoreei's sign-in, behind any tunnel or proxy.
- Chatbots reaching memoreei through the public listener are told that silence probably
  means the computer is asleep or offline.
- **The dashboard from anywhere, with a password.** Optional: set one on the new
  Security page or with `memoreei admin password`, then switch on **Manage memoreei from
  anywhere** (`memoreei admin remote on`), and the dashboard also answers at your
  Memoreei Cloud or own-tunnel address and on your network, to the password. Without a
  password nothing changes: it answers only on the computer. Optional 2FA by
  authenticator app, with recovery codes. Chatbots asking to connect can then be approved
  from their own sign-in page, after signing in. Failed sign-ins are rate-limited without
  any lockout a stranger could use, and listed; the password and 2FA are changed, and
  reset (`memoreei admin reset`), only on the computer. One-time links, and the sessions
  they start, never work away from it. Passwords are hashed with scrypt; everything is
  kept in the encrypted database.

### Changed
- **The dashboard's Clients page is now Connections**: everything that can read your
  messages in one table, chatbots that signed in and keys alike, each with a Remove
  button, under how this computer is reached. `/admin/keys` still leads there. The
  welcome screen's second step is "Connect a chatbot or app", and the status page counts
  connections rather than keys. Until Claude.ai and ChatGPT can reach the computer, it
  offers two equal ways for them to: Memoreei Cloud, or your own address (a tunnel, a
  reverse proxy or a forwarded port). With nothing connected yet, it's one card.
- **The dashboard, all pages:** focus rings you can see on the light theme (teal; amber
  in dark mode and on the sidebar), tables that scroll inside their card on a phone,
  the "Choose file" button readable in dark mode, and Copy buttons that work over plain
  http from another device on your network.
- **The database is always encrypted** (SQLCipher, AES-256, with a random 256-bit key).
  The key is kept in GNOME Keyring or KWallet on a Linux desktop, and otherwise in
  `memoreei.key` beside the database, mode 600 (the Mac too, until Memoreei.app has a
  Developer ID); `MEMOREEI_DB_KEY` in the environment overrides both, for containers.
  An existing database is encrypted on its first start, about 7 seconds for 150,000
  messages, and opening one afterwards costs milliseconds. A wrong or missing key stops
  memoreei with a message saying where it looked, rather than "file is not a database".
  `memoreei config` shows where the key is. Back up the key with the database. **Back
  up the database before upgrading:** 0.4.x can't open it once it's encrypted, so going
  back means restoring that copy.
- **Sources' tokens and passwords live in the encrypted database**, not in
  `config.env`: Gmail's app password, the Discord, Telegram and Slack bot tokens, the
  Matrix and Mastodon access tokens, Signal's key and `OPENAI_API_KEY`. The dashboard
  and `memoreei setup` save them there. Ones already in `config.env` (or added there by
  hand) move in at the next start and are removed from the file; the environment still
  wins over both.

## [0.4.7] - 2026-10-12

People by name or number, filters before ranking, and tools a small local model can use,
tried on the Mac as rc1 and rc2. Nothing changed since 0.4.7rc2. On the 4 GB MacBook
Air the server itself went from 576 MB under rc1 to 461 MB under rc2: macOS gave back
part of the copy that Linux kept, so the saving there is smaller than rc2's figures,
which were measured on Linux.

## [0.4.7rc2] - 2026-10-12

### Fixed
- **The search index takes about 250 MB less memory.** Building it held every embedding
  twice, once as read from the database and once in the index, and the second copy was
  never given back to the system. With 155,710 messages the server held 571 MB for the
  index (514 MB in 0.4.6); now it holds 311 MB, and building it peaks at 344 MB, not
  606 MB. A 4 GB Mac felt the difference.

## [0.4.7rc1] - 2026-10-12

### Changed
- **Search finds people by name or number.** `participant` takes a name, part of one or
  a phone number in any format, and finds that person on every app, joined through your
  contacts and the number each WhatsApp and Signal message came from. Before, it had to
  match the stored sender exactly: a name missed every iMessage, a number everything
  else. A name that fits several people searches all of them and says so.
- **Filters narrow the search before it ranks.** They used to be applied to the top 30
  matches from everyone, so a filtered search on a busy topic could come back empty.
- **Keyword search no longer needs every word.** Messages with all of them still come
  first; after those, ones with only the rarer words fill in. "What did he say he
  ordered" now finds the message that names what he ordered.
- New `participant_scope`: `conversation` (default; what they wrote, plus both sides of
  your one-to-one chats), `sent`, or `any_chat`. `source` takes a platform (`signal`) as
  well as a source id. Dates are in the server's time zone, and `before` includes its
  whole day.
- **The network tools return objects.** `search_memoreei` returns `{results, people,
  note}`; `note` says why results are empty or broader than asked. Each result gives
  `date`, `platform`, `chat`, `group` and `sender` in plain words, names in place of
  numbers where your contacts know them; `participants`, `contact_name`, `score` and the
  raw metadata are gone. `get_context` returns `{messages}`, counts messages rather than
  minutes, and marks the one asked about. `list_sources` groups chats by person and
  lists the 30 most-messaged people and groups, with counts of the rest, instead of
  every source; `name` finds anyone else. The full list ran to ~27k tokens on a large
  archive, more than a small model can read.
- The server describes every parameter with an example, sends instructions, declares
  output schemas and marks its read tools read-only. Mistakes come back as errors that
  say what to pass instead.
- **Unknown parameter names are no longer ignored.** A model that passed `person` for
  `participant` got an unfiltered search that looked like an answer. Plain stand-ins
  (`person`, `id`, `since`, `window`, …) are now mapped to the real parameter, and
  anything else is refused with the list of parameters the tool takes.
- `memoreei search` takes `--person`, `--scope`, `--after` and `--before`.

### Fixed
- `get_context` returns the messages around the one asked about. It looked within a
  few minutes either side and took the earliest, so in a chat whose messages are
  seconds apart every anchor came back as the chat's first messages.
- Punctuation in a search no longer fails it: a path, a URL, a hyphenated word or a file
  name gave "fts5: syntax error" instead of results.

### Added
- Signal messages keep their sender's phone number, and messages stored earlier get it
  on the next sync, once.
- `MEMOREEI_ME`: who "me" is, when your account's full name isn't enough.

## [0.4.6] - 2026-10-10

The Mac app on macOS 11 Big Sur, tried on a Big Sur MacBook and on macOS 12. Nothing
changed since 0.4.6rc1.

## [0.4.6rc1] - 2026-10-07

### Changed
- The Mac app runs on macOS 11 Big Sur, not only 12 and later. Nothing it bundles
  needed 12: the same pinned dependencies resolve for 11 unchanged.

## [0.4.5] - 2026-10-07

### Fixed
- Search stops failing with "could not broadcast input array" once the server has
  added new messages to an index of more than one. Every search failed from then on,
  until the server was restarted.

## [0.4.4] - 2026-10-02

### Fixed
- The Sources page no longer shows the old "Signal Desktop: not yet" placeholder beside
  the Signal source that replaced it.

## [0.4.3] - 2026-10-02

### Added
- **Signal**, read from Signal Desktop's own database on macOS and Linux. Choose
  *Connect* under Sources (offered once Signal Desktop is set up) or `memoreei setup
  signal`: that reads Signal's database key from the Keychain, GNOME Keyring or KWallet,
  once, and saves it, so nothing asks again unless Signal is reinstalled or relinked. On
  a Mac, macOS asks whether *Memoreei Server* may have it. Texts, captions, links,
  stories, group changes, calls and timer changes are kept; photos and files become
  labels like "[Photo] caption". Reactions are added to the message they're on, an edit
  keeps the original and adds the new wording as "[edited] …", and a message deleted
  (for everyone, or gone from Signal Desktop any other way) is marked `deleted` rather
  than removed. Disappearing messages are never stored; the status page counts them,
  beside the newest Signal message's age.

### Changed
- The Signal connector is new: the old one read a plain key that Signal stopped writing
  in 2024, and columns Signal has since renamed. `SIGNAL_DB_PATH` and
  `SIGNAL_CONFIG_PATH` are gone; `SIGNAL_DIR` replaces both. `sync_signal` takes no
  arguments.
- `sqlcipher3` is a dependency (and `secretstorage` on Linux), replacing the optional
  `pysqlcipher3`; `memoreei[signal]` still installs.

## [0.4.2] - 2026-10-02

### Added
- **WhatsApp**, read from WhatsApp for Mac's own database: texts, captions, shared links
  and document names, with senders named from WhatsApp's address book, including group
  members and people WhatsApp knows only by an anonymous ID. Set it up under Sources in
  the dashboard (offered when WhatsApp for Mac is installed), or `memoreei setup
  whatsapp`; `WHATSAPP_DB_PATH` can name an iPhone backup's `ChatStorage.sqlite`
  instead. Each chat is a source, `whatsapp:<WhatsApp ID>`, shown by its name.
- The status page shows how old the newest WhatsApp message is, since a linked Mac
  whose phone has been offline for weeks stops syncing without saying so.

### Changed
- **`search_memory` is now `search_memoreei`.** Next to every other server's tools it
  read as a generic "memory" search, which is easy to mistake for the client's own
  memory. Clients that call it by name need the new name; nothing else changed.
- The local tools follow: `add_memory` is `add_memoreei` and `refresh_memory` is
  `refresh_memoreei`. The dashboard counts memoreeis.

### Removed
- The WhatsApp `.txt` export importer: `memoreei import whatsapp`, the `ingest_whatsapp`
  tool and the dashboard's upload for it. It read only US-format dates, so an export
  from most of the world parsed as nothing. A registered `.txt` import from before now
  says it's unsupported on each sync, and `memoreei import forget <id>` removes it.
  Messages it already imported stay where they are.
- The sample chats are JSON Lines now (`data/samples/*.jsonl`), and the smoke tests
  import them with `memoreei import json`.

## [0.4.1] - 2026-09-27

### Added
- The log says `Full Disk Access: ok` when an iMessage sync first reads the Messages
  database, and again after one that couldn't. Access was checked only at startup, so a
  grant made after it left `missing` as the log's last word.
- The dashboard's Server card on a Mac: Start at login, the log, and Stop, which quits
  Memoreei.app. Until now those were only in the menu bar.

### Changed
- **A new look**, everywhere: a teal tile with an amber speech bubble for an icon, and
  the dashboard, the Mac app's menu and windows, the disk image and the Linux dialogs
  redrawn to match. The dashboard gains a sidebar, a status page that leads with what's
  stored, and a welcome page for a new install; it follows the system into dark mode.
- The Mac menu's items are *Open Dashboard*, *Allow Access to Messages…* and *Update to
  X…*. Full Disk Access takes three steps now: current macOS has no padlock to click.
- Setup's list of sources has no emoji.

## [0.4.0] - 2026-09-27

Memoreei for Linux: a `.deb`, an `.rpm` and a tarball with the server, its Python and
the search model inside, running as a user service with the same dashboard as the Mac
app. The release candidate below is the detail; since 0.4.0rc1 only the README changed,
now shorter and corrected.

## [0.4.0rc1] - 2026-09-27

### Added
- **Linux packages**: a `.deb`, an `.rpm` and a tarball for x86_64 and aarch64, each with
  its own Python and the search model inside, for Ubuntu 20.04, Debian 11, RHEL 8,
  current Fedora and newer. The server runs as a systemd user unit for the person whose
  messages it reads, shipped disabled; the tarball installs into `~/.local` without root.
  See the README's *On Linux: a package*.
- `memoreei open`, which the Linux launcher runs: starts the service if it isn't
  running (the first time, also at login), waits for it, and opens the dashboard with a
  one-time link. When the port belongs to another user's Memoreei, it says so and how to
  pick another.
- On Linux the dashboard switches *Start at login* and *Start at boot* (linger), shows
  the service's log, stops the server, and says when a new release is out (packaged
  installs only).
- `memoreei admin-url` on a machine with no display also prints the `ssh -L` that brings
  the dashboard to the computer you're at.

### Changed
- **The Linux home directory is `~/.local/share/memoreei`** (`$XDG_DATA_HOME/memoreei`),
  not `~/.memoreei`. Nothing is moved: to keep using `~/.memoreei`, set
  `MEMOREEI_HOME=~/.memoreei` (in `~/.config/memoreei/env` for the packages). A pip
  service installed before this version keeps running on `~/.memoreei`, but the
  `memoreei` command now looks in the new place, and so would a `memoreei service
  install`: move the data, or export `MEMOREEI_HOME=~/.memoreei`, before running it. The
  dashboard says where the old data is.
- `memoreei serve --http` won't start when its port is taken, and says by whom. It exits
  75, which the packaged unit doesn't restart on.
- The Signal connector says that Signal Desktop's `encryptedKey` can't be read yet,
  instead of failing on a missing `key`.

### Removed
- The Docker image and `docker-compose.yml`, which had never been run, and with them
  `MEMOREEI_ADMIN_REMOTE`. The dashboard only answers on the machine it runs on; reach a
  headless one through `ssh -L`.

## [0.3.1] - 2026-09-26

### Fixed
- `search_memory` took most of a minute on a database of 100k-odd messages, long enough
  for MCP clients to time out: every search read every embedding out of SQLite and
  scored them one at a time in Python. The embeddings are now held in memory as one
  matrix and scored in a single product, and whole rows are read for the winners alone.
  A search takes about a tenth of a second on an Intel MacBook Air.
- The server loads the embedding model and the vector index in the background as it
  starts, so the first client after a restart doesn't wait for either. When another
  process writes to the database (an import beside the server), the index is rebuilt in
  the background and searches carry on meanwhile.
- The model loads from its cache without asking Hugging Face first, and only downloads
  when it isn't there.
- The iMessage sync wrote chat names into the log through its progress bars. There are
  no progress bars now when stderr isn't a terminal, and no chat names in them when it is.

## [0.3.0] - 2026-09-26

memoreei is a network server that asks for a key, and on a Mac an app: Memoreei.app,
with the server, its Python and the search model inside, set up from a dashboard in
the browser. The release candidates below are the detail; nothing changed since
0.3.0rc6.

## [0.3.0rc6] - 2026-09-26

### Fixed
- The embedding model was downloaded to `/tmp/fastembed_cache`, fastembed's default:
  after one user's download no other user on the machine could write there (the first
  import failed with "Could not load model … from any source"), and a reboot emptied it.
  It now goes to a per-user cache, `~/.cache/memoreei/models` (`~/Library/Caches/Memoreei/models`
  on macOS); `FASTEMBED_CACHE_PATH` still wins. The Docker image keeps it in `/data`.
- Container and VM bridges (`docker0`, `br-…`, `veth…`, `virbr…`) are no longer offered
  as server addresses in client setup.

### Added
- `memoreei --version`.
- The README says Debian and Ubuntu need `python3-venv` before the first step.

## [0.3.0rc5] - 2026-09-26

### Added
- The dashboard's home page walks a new install through setup: add a source, then add
  a client, each a button, gone once both are done.
- The DMG opens on the familiar window: Memoreei, an arrow, the Applications folder,
  and a line saying to drag one onto the other. The layout is `dmgbuild`'s, on
  create-dmg's background.

### Changed
- Saving a source in the dashboard starts its first sync at once and returns to the
  status page, instead of waiting for the next automatic round.

## [0.3.0rc4] - 2026-09-26

### Fixed
- The dashboard refused its own plain forms ("Cross-origin request refused"), so
  iMessage couldn't be set up and *Sign out* failed. Its `no-referrer` policy made
  browsers send `Origin: null`; it's now `same-origin`, and a `null` origin falls back to
  `Sec-Fetch-Site`. Refused dashboard requests are logged.
- Memoreei.app's setup window comes back to the front after the firewall's "accept
  incoming connections?" prompt, instead of staying behind the browser.
- The README's first-launch step for the unsigned app: open it from Finder, since
  Launchpad and Spotlight offer no way past Gatekeeper.

## [0.3.0rc3] - 2026-09-26

### Added
- **Memoreei.app for macOS**: a menu-bar app with the server and its own Python inside,
  for macOS 12 or newer, as `Memoreei-arm64.dmg` and `Memoreei-x86_64.dmg` on each
  GitHub release. It walks you through Full Disk Access (granted to Memoreei, not to a
  Python interpreter), starts at login, restarts the server if it crashes, and says when
  an update is out. Unsigned for now: open it the first time with *Open Anyway*. Run it
  from Applications (it asks to be moved there if opened from the disk image); if you
  move it, the copy you open is the one that starts at login.
- **A web dashboard at `/admin`**: status, sources, and client keys (create, show once
  with client setup, revoke), with *Sync now*. It answers only on the machine the server
  runs on, unless `MEMOREEI_ADMIN_REMOTE=true` (the Docker image sets it), and only
  after signing in with a one-time link from `memoreei admin-url`. The sources page offers
  iMessage for now; the rest stay in `memoreei setup` until each is tested there.
- `memoreei admin-url`, and a `python -m memoreei` entry point.

### Changed
- **On macOS the home directory is `~/Library/Application Support/Memoreei`**, shared
  with Memoreei.app. Linux keeps `~/.memoreei`, Docker keeps `/data`, and `--home` /
  `MEMOREEI_HOME` still override. There's no automatic move: to keep an existing Mac
  install, move `~/.memoreei` there by hand, or set `MEMOREEI_HOME=~/.memoreei`.
- `serve --http` starts with no API keys, and refuses every client until one exists, so
  the first key can be made in the dashboard.
- The macOS service's launchd label is now `cafe.caleb.Memoreei.service` (was
  `com.memoreei.server`, a domain the project doesn't own). Run `memoreei service
  uninstall` with the old version before upgrading, then `service install` again.
- Background sync picks up `AUTO_SYNC` and the interval from `config.env` each round, so
  changing them (as the dashboard does) needs no restart.

### Fixed
- `memoreei status` crashed on any database with messages in it.
- `memoreei search` left its database open when nothing matched, and aiosqlite 0.22
  complained on exit.

## [0.3.0rc2] - 2026-09-26

memoreei becomes a network server that asks for a key. (`v0.3.0rc1` was tagged but never
published: its release tests failed on a fresh install, against mcp 2.x.)

### Breaking
- **SSE is gone.** `memoreei serve --sse` is replaced by `memoreei serve --http`, which
  serves MCP's Streamable HTTP transport at `/mcp`. Clients connect with
  `--transport http` to `http://<server-ip>:3679/mcp`.
- **Default port is 3679**, not 8080.
- **The network server needs an API key.** Every request needs
  `Authorization: Bearer <key>`, and `serve --http` refuses to start until one exists.
  Create them with `memoreei key create <name>`.
- **Config moved to `~/.memoreei/config.env`**, next to `memoreei.db`. memoreei no longer
  looks for `.env` in its source tree, and the database defaults to
  `~/.memoreei/memoreei.db` rather than `./memoreei.db`. A `.env` in the current
  directory still overrides, for development. There is no automatic migration: move
  your old `.env` to `~/.memoreei/config.env` by hand.
- **Smaller tool surface over the network.** Only `search_memory`, `get_context`,
  `list_sources` and `sync` are offered over HTTP. `add_memory` and every `sync_*`,
  `import_*` and `ingest_*` tool are local (stdio) only.
- `memoreei service install` now runs `serve --http` on port 3679 and reads
  `~/.memoreei/config.env`; reinstall the service after upgrading.

### Added
- `memoreei key create|list|revoke`: named API keys, one per client. Shown once at
  creation, stored only as sha256 hashes. `create` prints a ready-to-paste
  `claude mcp add` command and `.mcp.json` snippet with this machine's addresses (or
  `MEMOREEI_PUBLIC_URL`) filled in.
- `memoreei serve --http [--host] [--port] [--tls-cert --tls-key]`, and the matching
  `MEMOREEI_HOST`, `MEMOREEI_PORT`, `MEMOREEI_TLS_CERT`, `MEMOREEI_TLS_KEY` settings.
- `MEMOREEI_PUBLIC_URL`, for servers behind a reverse proxy.
- `--home` and `MEMOREEI_HOME` to use a home directory other than `~/.memoreei`.
- An argument-free `sync` tool, and `memoreei sync` with no argument now does the same:
  runs every configured connector, then re-reads registered import files that changed.
- Import files are remembered: every `memoreei import …` registers its file.
  `memoreei import list` and `memoreei import forget <id>` manage them.
- `memoreei import messenger|instagram|json|csv`, joining the existing importers.
- `memoreei setup` offers to create the first API key.
- Requests to the network server are logged with the name of the key that made them.

### Fixed
- `mcp` is pinned below 2.0, whose FastMCP rename broke fresh installs.
- JSON and CSV imports identify rows by content rather than position, so re-importing a
  re-exported or reordered file adds only the new rows instead of duplicating them.
- The Docker image builds (it was missing `README.md`) and keeps config and database in
  the one `/data` volume.
- Release candidates are marked as pre-releases on GitHub.

## [0.2.1] - 2026-03-31

### Added
- `memoreei setup` — interactive CLI for configuring connectors (checkbox multi-select)
- First-run DB path prompt with sensible default (`~/.memoreei/memoreei.db`)
- GitHub Actions CI (tests on push/PR, Python 3.11–3.13)
- GitHub Actions release workflow (auto-publish to PyPI on tag)
- Tests for FTS5 query sanitizer edge cases (apostrophes, quotes, parens, wildcards)
- Tests for `memoreei setup` CLI command (single connector, interactive, fresh env)
- `--reset` flag for `memoreei setup` to clear and reconfigure connectors
- Configured connector markers (✓) in interactive setup mode
- Progress output for `memoreei sync` command
- pytest-cov for test coverage reporting
- Coverage reporting in CI workflow
- GitHub Actions CI badge in README
- Codecov badge in README
- This changelog

### Changed
- `memoreei` with no subcommand now shows help instead of erroring
- Version bump to 0.2.1

### Fixed
- FTS5 syntax error on queries containing apostrophes or special characters

## [0.2.0] - 2026-03-30

### Added
- **7 new connectors**: iMessage, Discord Data Package, SMS Backup & Restore, Signal Desktop, Instagram, Facebook Messenger, Generic JSON/CSV
- `BaseConnector` abstract class and connector registry
- Centralized `Config` dataclass (`config.py`)
- CLI via typer: `memoreei serve|sync|search|status|config`
- `memoreei import` subcommands for WhatsApp, SMS, Discord packages
- CONTRIBUTING.md, architecture docs, connector docs, deployment guide
- Dockerfile and docker-compose.yml
- pyproject.toml packaging (PyPI-ready)
- Comprehensive test suite (190+ tests across 18 test files)

### Changed
- Sync is now on-demand only (opt-in background sync via `MEMOREEI_AUTO_SYNC=true`)
- README completely rewritten for open source
- Removed `usecases/` directory, added `examples/`

### Security
- Scrubbed all hardcoded personal data from source and git history
- Added `.internal/` gitignored directory for local-only context

## [0.1.0] - 2026-03-28

### Added
- Initial hackathon build
- WhatsApp, Discord, Telegram, Slack, Matrix, Mastodon, Gmail connectors
- Hybrid search (BM25 + vector with Reciprocal Rank Fusion)
- MCP server with 21 tools
- FastEmbed offline embeddings (ONNX)
- Movie Ring and Contact Dossier example apps

[Unreleased]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.4...HEAD
[0.5.4]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.3...v0.5.4
[0.5.3]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0rc5...v0.5.0
[0.5.0rc5]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0rc4...v0.5.0rc5
[0.5.0rc4]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0rc3...v0.5.0rc4
[0.5.0rc3]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0rc2...v0.5.0rc3
[0.5.0rc2]: https://github.com/CalebChristiansen/Memoreei/compare/v0.5.0rc1...v0.5.0rc2
[0.5.0rc1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.7...v0.5.0rc1
[0.4.7]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.6...v0.4.7
[0.4.7rc2]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.7rc1...v0.4.7rc2
[0.4.7rc1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.6...v0.4.7rc1
[0.4.6]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.5...v0.4.6
[0.4.6rc1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.5...v0.4.6rc1
[0.4.5]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.1...v0.4.0
[0.4.0rc1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.1...v0.4.0rc1
[0.3.1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/CalebChristiansen/Memoreei/compare/v0.2.2...v0.3.0
[0.3.0rc6]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.0rc5...v0.3.0rc6
[0.3.0rc5]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.0rc4...v0.3.0rc5
[0.3.0rc4]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.0rc3...v0.3.0rc4
[0.3.0rc3]: https://github.com/CalebChristiansen/Memoreei/compare/v0.3.0rc2...v0.3.0rc3
[0.3.0rc2]: https://github.com/CalebChristiansen/Memoreei/compare/v0.2.2...v0.3.0rc2
[0.2.1]: https://github.com/CalebChristiansen/Memoreei/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/CalebChristiansen/Memoreei/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/CalebChristiansen/Memoreei/releases/tag/v0.1.0
