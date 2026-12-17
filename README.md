# Memoreei

**Remember every conversation you've ever had.**

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![CI](https://github.com/CalebChristiansen/Memoreei/actions/workflows/ci.yml/badge.svg)](https://github.com/CalebChristiansen/Memoreei/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/memoreei)](https://pypi.org/project/memoreei/)
[![codecov](https://codecov.io/gh/CalebChristiansen/Memoreei/graph/badge.svg)](https://codecov.io/gh/CalebChristiansen/Memoreei)

Memoreei is an open-source [MCP](https://modelcontextprotocol.io/) server that gives
your AI assistant a searchable memory of your messages: iMessage, WhatsApp, Signal,
Discord, Telegram, Slack, Gmail, Instagram and more. It keeps them in one encrypted SQLite
file on your machine and searches them by keyword and by meaning at once.

```
"What's my friend's favorite restaurant?"
"What did my sister say she wanted for her birthday?"
"How many times have I asked Dory to send that link again?"
```

Every assistant starts each conversation knowing nothing about you. With Memoreei, it
can look.

- **Local-first.** One SQLite file, encrypted. The default search model runs offline.
- **Hybrid search.** BM25 keywords and vector similarity, fused with Reciprocal Rank Fusion.
- **On your network.** One always-on machine serves every other one, each client with its own key.
- **Read-only to the network.** A key can search what's stored, never add to it or read a file.

---

## Install

Pick one. Each is the whole server; they differ in how it's packaged.

| You have | Get | Includes |
|---|---|---|
| a Mac | [Memoreei.app](#on-a-mac-memoreeiapp) | Python, the search model, a menu-bar app, iMessage |
| Windows 10 or 11 | [the installer](#on-windows-the-installer) | Python, the search model, a tray app, Gmail and Signal |
| Linux | [a .deb, .rpm or tarball](#on-linux-a-package) | Python, the search model, a user service |
| anything else | `pip install memoreei` ([below](#anywhere-else-pip)) | Python 3.10 or newer, which you bring |

Everything Memoreei knows lives in one home directory: `config.env` for settings,
`memoreei.db` for the memories and the credentials, encrypted, and usually
`memoreei.key`, its key ([Privacy](#privacy)). That's `~/Library/Application
Support/Memoreei` on macOS, `%LOCALAPPDATA%\Memoreei` on Windows,
`~/.local/share/memoreei` on Linux and `~/.memoreei` elsewhere. Point it somewhere else with `--home <dir>` or `MEMOREEI_HOME`.

### On a Mac: Memoreei.app

1. **Download** the DMG from the [latest release](https://github.com/CalebChristiansen/Memoreei/releases/latest):
   `Memoreei-arm64.dmg` for Apple silicon (About This Mac says *Chip Apple M…*),
   `Memoreei-x86_64.dmg` for Intel. macOS 11 or newer.
2. **Drag Memoreei into Applications.**
3. **Open it the first time from Finder.** The app isn't signed by Apple yet, so a
   double-click, Launchpad or Spotlight won't open it. On macOS 11–14, **right-click →
   Open**, then **Open**. On macOS 15 and later, double-click once, then System Settings
   → Privacy & Security → **Open Anyway**. Once per download.
4. **Full Disk Access**, which iMessage needs. macOS gives apps no way to ask, so a
   window shows the clicks: unlock, drag Memoreei into the list, tick its box. When macOS
   offers to **Quit & Reopen** Memoreei, take it: Memoreei comes back where it left off.
5. **The firewall.** Memoreei tells you when macOS is about to ask whether *Memoreei
   Server* may accept incoming connections: **Allow**, or other machines can't reach it.
6. **The dashboard** opens in your browser. Set up iMessage under **Sources**, and
   Apple Notes, and WhatsApp or Signal too if WhatsApp for Mac or Signal Desktop is installed (Signal's
   *Connect* asks macOS once for its key: choose **Allow**). Then create a key under
   **Connections** for each machine or app that will search.

Memoreei then lives in the menu bar and starts at login. **Open Dashboard** signs you in
to the dashboard; **Quit** stops the server too.

**Updates.** The menu says *Update to X…*. Download the new DMG and replace the
app. Until Memoreei is signed, macOS treats each new version as a stranger and switches
its Full Disk Access off; the setup window reopens, and you switch it back on.

Data is in `~/Library/Application Support/Memoreei`, logs in `~/Library/Logs/Memoreei`
(**Show Log** in the menu). A pip-installed `memoreei` on the same Mac shares that data,
so `memoreei key list` in Terminal shows the app's keys. Don't run both servers at once;
the app will tell you if you try.

### On Windows: the installer

1. **Download** `Memoreei-Setup-x64.exe` from the [latest release](https://github.com/CalebChristiansen/Memoreei/releases/latest).
   Windows 10 (1809) or 11; on Windows on Arm it runs under emulation.
2. **Run it.** It isn't signed yet, so SmartScreen says *Windows protected your PC*:
   choose **More info**, then **Run anyway**. Once per download. It installs for you
   alone, with no administrator prompt, into `%LOCALAPPDATA%\Programs\Memoreei`.
   Ticking *Add the memoreei command to PATH* gives you the CLI in a terminal.
3. **The welcome window** says where Memoreei lives (the notification area, by the
   clock) and asks whether to start it when you sign in.
4. **The firewall.** Next, Windows asks whether *Memoreei Server* may communicate on your
   networks: **Allow** on private networks if your phone or another computer at home
   should reach it. Memoreei Cloud and this computer's own apps work either way.
5. **The dashboard** opens in your browser. Add your Gmail accounts under **Sources →
   Email**, each with a Google App Password ([below](#sources)), and Signal if Signal
   Desktop is installed. Then create a key under **Connections** for each machine or app
   that will search.

Memoreei then lives in the notification area. Clicking its icon opens the dashboard; its
menu also has **Connections…**, **Add Gmail Account…**, **Start at Login**, **Show
Log** and **Quit**, which stops the server too. There's no Full Disk Access to grant:
Windows lets your own programs read your own files.

**Updates.** The menu says *Update to X…*. Download the new installer and run it: it
closes Memoreei, replaces it, and keeps your data.

Data is in `%LOCALAPPDATA%\Memoreei`, the log in its `Logs` folder (**Show Log**).
Uninstalling asks whether to delete the data too; it keeps it unless you say so.

### On Linux: a package

Ubuntu 20.04, Debian 11, RHEL and Rocky 8, current Fedora, or newer; x86_64 or ARM64.

1. **Download** from [Releases](https://github.com/CalebChristiansen/Memoreei/releases):
   - Ubuntu, Debian: `memoreei_X.Y.Z_amd64.deb` (`arm64` on ARM, such as a Raspberry Pi)
   - Fedora, RHEL, Rocky: `memoreei-X.Y.Z.x86_64.rpm` (`aarch64` on ARM)
   - anything else, or without root: `memoreei-X.Y.Z-linux-x86_64.tar.gz` (`aarch64` on ARM)
2. **Install it**, by double-clicking it or:
   ```bash
   sudo apt install ./memoreei_*.deb        # Ubuntu, Debian
   sudo dnf install ./memoreei-*.rpm        # Fedora, RHEL, Rocky
   tar xzf memoreei-*-linux-*.tar.gz && memoreei-*-linux-*/install.sh   # into ~/.local, no root
   ```
3. **Open Memoreei** from your applications. It starts the server, sets it to start at
   login, and opens the dashboard. Create a key under **Connections** for each machine or
   app that will search.
4. **Add sources.** Signal, if Signal Desktop is set up, is under **Sources** in the
   dashboard: *Connect* reads its key from your desktop's keyring. The other live
   connectors are set up in a terminal for now, with `memoreei setup`, and chat exports
   with `memoreei import …`.

**No desktop?** The same package, from a terminal:

```bash
memoreei service install     # start now and at every login; offers to start at boot too
memoreei key create laptop   # one key per client
memoreei admin-url           # how to reach the dashboard from your own computer
```

The server is the systemd user unit `memoreei.service`. Data is in
`~/.local/share/memoreei`, the program in `/opt/memoreei` (or `~/.local/opt/memoreei`
from the tarball). Settings go in `config.env`, except `MEMOREEI_HOME` itself, which
goes in `~/.config/memoreei/env`.

**Updates.** The dashboard says when there's a new release. Install it the same way; a
running Memoreei restarts on the new version by itself.

**Two people, one computer?** The first to start gets port 3679; the second sets
`MEMOREEI_PORT=3680` in their `config.env`.

**Coming from pip?** Before 0.4, Linux data lived in `~/.memoreei`, and nothing moves
it. Either `mv ~/.memoreei ~/.local/share/memoreei`, or put `MEMOREEI_HOME=~/.memoreei`
in `~/.config/memoreei/env`.

**Uninstall** with `sudo apt remove memoreei`, `sudo dnf remove memoreei`, or
`install.sh --uninstall`. Your data stays.

### Anywhere else: pip

```bash
python3 -m venv ~/memoreei-venv && source ~/memoreei-venv/bin/activate
pip install memoreei          # --pre for a release candidate
memoreei setup                # pick connectors, enter credentials, make the first key
memoreei sync                 # pull in messages
```

On Debian and Ubuntu, `sudo apt install python3-venv` first. To keep the network server
running in the background (launchd on macOS, a systemd user unit on Linux):

```bash
memoreei service install      # starts at login, restarts if it crashes
memoreei service status | logs | uninstall
```

On a headless Linux box, `loginctl enable-linger $USER` once, so it starts at boot rather
than at your first login. To update: `pip install --upgrade memoreei`, then
`memoreei service install` again.

**macOS via pip.** iMessage needs Full Disk Access for the Python behind your
virtualenv, which is buried somewhere nobody finds by hand. `memoreei service
grant-access` opens System Settings and a Finder window with the right file already
selected; drag it in, switch it on, and it checks the result. The firewall asks about
the same Python the first time the server starts: **Allow**. The app does all of this
for you, which is the argument for the app.

---

## Connect a client

### On the same machine

The client starts Memoreei itself and talks over stdio: no network, no key, and every
tool, including the imports. For Claude Code, `claude mcp add memoreei -- memoreei serve`.
Elsewhere (`.mcp.json`, `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "memoreei": { "command": "memoreei", "args": ["serve"] }
  }
}
```

Use the full path (`which memoreei`) if it's in a virtualenv your client doesn't know.

### Over the network

Create a key per client, in the dashboard or with `memoreei key create laptop`. The key
is shown once, with ready-to-paste setup and this machine's address filled in:

```bash
claude mcp add --transport http memoreei http://<server-ip>:3679/mcp \
  --header "Authorization: Bearer <key>"
```

or, in a project's `.mcp.json`, with the key kept in an environment variable:

```json
{
  "mcpServers": {
    "memoreei": {
      "type": "http",
      "url": "http://<server-ip>:3679/mcp",
      "headers": { "Authorization": "Bearer ${MEMOREEI_KEY}" }
    }
  }
}
```

Any MCP client with Streamable HTTP and custom headers works the same way. A lost laptop
costs one `memoreei key revoke laptop`; `memoreei key list` shows when each key was last
used.

### From Claude.ai, ChatGPT and agents

Claude.ai and ChatGPT call from their own servers, not your browser, so they can't reach
your home network, and they sign in with OAuth rather than a pasted key. Memoreei has a
second, stricter front door for them, the **public listener**: it answers `/mcp`, the
sign-in, and the OAuth metadata that tells a chatbot where to sign in, and nothing else
(the dashboard only if you [open it from anywhere](#from-anywhere)). Agents that only send a header can use
your `mem_` keys there too. Failed attempts are rate-limited, and every call is listed on
the dashboard's Connections page: when, which chatbot or key, which tool, from where. It's off
until you choose one of the two ways below.

#### Approving a chatbot

Memoreei signs chatbots in itself, and **you approve each one on the computer memoreei
runs on**. Add memoreei's address as a connector in Claude or ChatGPT (or sign in from an
agent) and it opens a page with a short code, like `K7QM`, that waits for you. On the
computer, approve that code:

- on the dashboard's Connections page (every page shows a note while one waits), or
- with `memoreei chatbots approve K7QM`, or
- from the desktop notification, where there is a desktop, or
- away from the computer, if you've [opened the dashboard from anywhere](#from-anywhere):
  the chatbot's page offers **Sign in to approve it here**, and sends you back to the
  chatbot once you have.

The chatbot's page moves on by itself within a couple of seconds. Only approve a code you
just asked for: anyone can ask, and approving lets them read your messages. Compare the
code, and check the name and address beside it. A chatbot with a published client
document shows its own address (`claude.ai`, `chatgpt.com`); an app that registered
itself is marked "it named itself", because it could have called itself anything.
Requests that nobody answers lapse after ten minutes.

Agents without a browser (`hermes mcp login --flow device`) get the same kind of code to
approve the same way.

`memoreei chatbots list` shows who's waiting and who's connected; **Remove** on the Cloud
page, or `memoreei chatbots remove <id>`, cuts one off at once. Its next call fails, not
its next sign-in. Sign-in tokens are memoreei's own: access tokens last ten minutes,
refresh tokens are signed by memoreei, replaced on every use, and stop after a month
unused, and an old one turning up again (someone else has a copy) cancels that chatbot's
sign-in altogether. Nobody else, Memoreei Cloud included, can mint a token for your
memoreei.

#### Memoreei Cloud

The easy way to give memoreei an address. `memoreei cloud connect` (or **Connect to
Memoreei Cloud** in the dashboard) opens a sign-in page, you approve this computer there,
and it gets an address like `https://k3x9q2mfa7td.memoreei.net/mcp` to add as a connector
in Claude or ChatGPT. Nothing to open on your router: memoreei holds a connection out to
the relay, and chatbots reach it through that. Your messages stay on your computer. The
relay carries TLS it can't open: the certificate's key is made on your computer and never
leaves it. Your Memoreei Cloud account is for the address; chatbots sign in to memoreei
itself, as above. `memoreei cloud status` says whether it's online; `memoreei cloud
disconnect` takes the computer off your account. While the computer sleeps, chatbots
can't reach it, and memoreei tells them to say so. **Stay awake while plugged in**, on
the Connections page or `memoreei stay-awake on`, holds off sleep on AC power while
chatbots can reach memoreei (this way or your own): `caffeinate -s` on a Mac,
`systemd-inhibit` on Linux. On battery the computer sleeps as usual, and closing a
laptop's lid still sleeps it. Memoreei.app's menu has **Connections…** for all of this.

Nothing contacts Memoreei Cloud until you connect. To hide the offer, set
`MEMOREEI_CLOUD_OFFER=0`. Once connected, memoreei suggests a dashboard password, so you
can [manage it from anywhere](#from-anywhere); `MEMOREEI_PASSWORD_OFFER=0` hides that too.

#### Your own tunnel

Memoreei Cloud uses nothing but standards, so you can bring your own address instead:
turn on the public listener and point a tunnel or proxy at it (Cloudflare Tunnel,
Tailscale Funnel, ngrok, Caddy), or forward a port and let memoreei serve TLS itself.

```bash
MEMOREEI_PUBLIC_PORT=3680                                  # the public listener
MEMOREEI_PUBLIC_MCP_URL=https://memories.example.com/mcp   # the https address clients use
```

Chatbots then sign in at that address and are approved [as above](#approving-a-chatbot).
The public listener has one identity at a time, so it's this or Memoreei Cloud. **The
full guide, with each kind of tunnel, a reverse proxy, a forwarded port and the
certificate, is at [docs.memoreei.com/self-host](https://docs.memoreei.com/self-host).**

---

## Run it as a network server

The network server speaks MCP's Streamable HTTP at `/mcp` on port 3679, and refuses
every request without a key. There is no way to run it open. The app, the Linux package
and `memoreei service install` all run it for you; by hand, it's `memoreei serve --http`.

Port 3679 spells DORY on a phone keypad. It is officially registered to the Apple
Newton's dock sync, a device discontinued in 1998, which is not expected to object.
Change it with `--port` or `MEMOREEI_PORT`.

### What the network can do

Search, and press one refresh button. A network client gets `search_memoreei`,
`get_context`, `list_sources` and `sync`, and nothing else. Several local tools take a
path on the server, and a key holder shouldn't be able to point one at your SSH keys and
search them back out. Filling the database is a local job.

`sync` takes no arguments: it runs the connectors configured on the server and re-reads
registered import files that have changed.

### The dashboard

`/admin` shows status, sources, client keys and the log, and switches start-at-login.
Unless you give it a password and open it [from anywhere](#from-anywhere), it answers only
on the server itself, after a one-time sign-in link:

```bash
memoreei admin-url     # http://localhost:3679/admin/login?token=…
```

The link works once, within five minutes, and signs that browser in for a month. With no
display, `admin-url` also prints the `ssh -L` that brings the dashboard to your laptop.
Dashboard sessions and API keys are separate: neither opens the other.

#### From anywhere

The dashboard can have a password. It's optional: without one, nothing above changes.
Set one on the dashboard's **Security** page, or:

```bash
memoreei admin password       # set or change it (--stdin for scripts)
memoreei admin remote on      # let the dashboard answer away from this computer
memoreei admin status         # password, 2FA, from anywhere, recent sign-ins
memoreei admin reset          # forgot it? removes the password and 2FA, here
```

The rule: **with no password, the dashboard answers only on the computer**, as above.
With a password and **Manage memoreei from anywhere** switched on, it also answers
elsewhere, to the password: at your [Memoreei Cloud](#memoreei-cloud) address
(`https://<name>.memoreei.net/admin/`), through [your own tunnel](#your-own-tunnel) at
`MEMOREEI_PUBLIC_MCP_URL`'s address, and on your network at this computer's address or
name (`http://192.168.1.5:3679/admin/`, plain HTTP, so prefer the https addresses on a
network you don't trust). Anyone who reaches it sees only a sign-in page. Through a
tunnel, the dashboard checks that `Host` and `Origin` name that public address, so the
tunnel must pass `Host` on unchanged (Cloudflare Tunnel, Tailscale Funnel and Caddy do).

- **2FA**, optional: a code from an authenticator app as well as the password. Set it up
  on the Security page (scan the QR code), and keep the ten recovery codes it shows
  once, for a lost phone.
- **Signing in** with the password lasts a week. On the computer, the one-time link
  still signs you in without it. A new password, or switching on 2FA, signs out every
  browser that signed in with the old way.
- **Failed sign-ins** away from the computer are limited per address and in all, and
  listed on the Security page. Nobody can lock you out by guessing: a browser you've
  signed in with before isn't held up by strangers' failures, and on the computer
  there's no limit at all.
- **Away from the computer, the password and 2FA can't be changed**, and the switch
  can only be turned off. So a stolen session can't lock you out, and a forgotten
  password is reset where memoreei runs.

#### Sign in by SSO

Instead of a password, the dashboard can trust an OpenID Connect provider: Okta, Entra,
Google, Authentik, Keycloak, WorkOS. **It's one or the other**: setting SSO up removes
the password and 2FA, and setting a password turns SSO off. On the computer, the
one-time link works either way, and away from it you still need **Manage memoreei from
anywhere** switched on.

Register memoreei with the provider as a web application (authorization code; PKCE is
always used), with the redirect URI `<the dashboard's address>/admin/sso/callback`, one
for each address you sign in at (`https://<name>.memoreei.net/admin/sso/callback` for
Memoreei Cloud). Then, on the computer:

```bash
memoreei admin sso set --issuer https://login.example.com --client-id … \
  --allow you@example.com --name "Example"   # asks for the client secret (--secret-stdin, or --public for none)
memoreei admin remote on
memoreei admin sso off                        # back to the computer only, or set a password
```

Or put them in `config.env`: `MEMOREEI_SSO_ISSUER`, `MEMOREEI_SSO_CLIENT_ID`,
`MEMOREEI_SSO_CLIENT_SECRET` (moved into the encrypted database at the next start),
`MEMOREEI_SSO_ALLOW` and `MEMOREEI_SSO_NAME`. A password left from before is removed when
memoreei starts. `MEMOREEI_SSO_ALLOW` says who may sign in, comma-separated: an email
counts only when the provider says it's verified, and anything without an `@` is a
subject, the ID token's `sub` (stable; the provider's ID for you). The ID token is checked
against the issuer's published keys, and for its issuer, audience, expiry and nonce. The
issuer must be https, or plain http on this computer's own loopback.

Whoever runs the provider can sign in as you, so pick one you'd trust with your messages.

### HTTPS

Plain HTTP is fine on a home network or a VPN. For anything public, put HTTPS in front,
and prefer the public listener (above), which answers only `/mcp`.
[Caddy](https://caddyserver.com) gets its own certificate:

```
memories.example.com {
    reverse_proxy <server-ip>:3679
}
```

and `MEMOREEI_PUBLIC_URL=https://memories.example.com` in `config.env` makes
`key create` print that URL. Or, with a certificate already in hand,
`memoreei serve --http --tls-cert cert.pem --tls-key key.pem` (or `MEMOREEI_TLS_CERT` and
`MEMOREEI_TLS_KEY` in `config.env`).

---

## Sources

| Source | How | Sees what the app deletes | Status |
|---|---|---|---|
| iMessage (macOS) | live, from `chat.db` | unsends; deletions (on any of your devices) | 🧪 Beta |
| WhatsApp (WhatsApp for Mac, or an iPhone backup) | live, from `ChatStorage.sqlite` | delete for everyone, delete for me, expiry | 🧪 Beta |
| Signal (Signal Desktop, macOS and Linux) | live, from Signal Desktop's database | delete for everyone, delete for me, expiry | 🧪 Beta |
| Apple Notes (macOS; iCloud and On My Mac) | live, read-only, from `NoteStore.sqlite` | notes moved to Recently Deleted or erased | 🧪 Beta |
| Email from Apple Mail (Gmail, iCloud, any account Mail has; several at once) | live, from Mail's files | mail Mail no longer has | 🧪 Beta |
| Gmail with an App Password (several accounts; how Windows reads Gmail) | live, over IMAP | mail deleted from Gmail | 🧪 Beta |
| Gmail (IMAP, one account, the older setup) | live | no | ✅ |
| Discord (bot) | live | no: only a live gateway hears deletions | ✅ |
| Telegram (bot) | live | no: the Bot API never says | ✅ |
| Slack (bot) | live | no: only the Events API says | ✅ |
| Matrix | live | redactions | ✅ |
| Mastodon | live | no | ✅ |
| Discord Data Package | import | — | ✅ |
| Facebook Messenger (data download) | import | — | ✅ |
| Instagram DMs (data download) | import | — | ✅ |
| Android SMS Backup & Restore (XML) | import | — | ✅ |
| Any JSON, JSON-lines, CSV or TSV | import | — | ✅ |
| Contacts (vCard, or macOS Contacts) | names for phone numbers | — | ✅ |
| Another memoreei (your other computers) | it pushes to this one | passes on its marks and deletes | 🧪 Beta |

**memoreei keeps disappearing messages, and what the app deletes, unless you tell it
not to.** A message that's unsent, deleted (for everyone or just for you, on any of your
devices) or reaches the end of its disappearing timer stays in memoreei, **marked**:
results say "deleted in Signal on 2026-11-09", "unsent in iMessage", "expired in
WhatsApp", and the Status page counts them. The mark goes with every copy sent to
another memoreei. memoreei can only keep what it read before it went: a message unsent
or expired between two syncs was never kept. To follow an app instead, so that what's
deleted there is deleted here (and from every memoreei this one sends to), name it in
`MEMOREEI_MIRROR_DELETIONS` in `config.env`: `signal,whatsapp`, or `all`. Turning it
on also deletes what was already kept and marked from those apps, at their next sync.
A memoreei only marks or mirrors the apps it reads itself; copies from another memoreei
follow that one.

**WhatsApp** is read from where WhatsApp for Mac keeps the chats it has synced from your
phone: texts, photo and video captions, shared links and document names. Stickers, voice
notes and reactions have no words to search, so they're skipped. Its database has the
same layout as the one in an iPhone backup, so `WHATSAPP_DB_PATH` can point at that
instead, on any OS. WhatsApp on Windows and Linux is WhatsApp Web, whose local copy is
encrypted with a key held by WhatsApp's servers, so there is nothing there to read.

**Apple Notes** is read from Notes' own database on the Mac, with the Full Disk Access
Memoreei already has for iMessage. Every note in iCloud and On My Mac is kept, one source
per folder (`notes:iCloud/Trips/Caving`), long notes in parts that each start with the
note's title. An edited note replaces its old text; one moved to Recently Deleted is
marked deleted. Locked notes give only their title, since their words are encrypted with
their own password. Notes kept in a Gmail or other mail account are mail, and come in
with Apple Mail. memoreei only reads Notes: it never writes a note.

**Signal** is read from Signal Desktop's database on the same computer. Its key is sealed
by the system keyring (the Keychain on a Mac, GNOME Keyring or KWallet on Linux, DPAPI on
Windows), so
connecting reads it once, when you choose *Connect* under Sources, and saves it; a Mac
asks first. Texts, captions, links, group changes and calls are kept. Reactions and edits
follow the message they belong to, with both wordings of an edit searchable, and a
message deleted or expired is kept and marked (above). Photos and files become labels,
never copies.

**Email** is read from the mail Apple Mail has already downloaded, for as many
accounts as it has: add them in Mail (Gmail signs in there with Apple's own Google
sign-in), let Mail download, then set up **Email** on the dashboard's Sources page, as
you would iMessage: it lists Mail's accounts, each with **Read it**. Its page also names
an account, keeps bulk mail and drafts or not, and stops reading it (keeping its mail,
or deleting it after asking). Each account's line counts what's stored while it's read;
a big mailbox's first read takes hours on an older Mac, using half its cores and a few
hundred MB. In a terminal, `memoreei mail` lists them and
`memoreei mail add <address>` reads one. memoreei never signs in to Google itself, so
there's nothing to set up there. Each thread is one chat in results, named by its
subject; quoted replies are cut, attachments are listed by name but never read, and
Spam, Trash and Drafts are left out (`memoreei mail set <address> --drafts` keeps
drafts). Newsletters and other bulk mail are kept but rank lower;
`memoreei mail set <address> --no-bulk` leaves them out. `memoreei mail remove
<address>` stops reading an account and keeps its mail, unless `--delete-mail`.
Reading Mail's files needs Full Disk Access, which Memoreei.app has.

**Gmail with an App Password** is how memoreei reads Gmail where there's no Apple Mail:
on Windows, on a server, anywhere. On the Email page, **Add a Gmail account** takes the
address and an [App Password](https://myaccount.google.com/apppasswords) (Google
offers them once 2-Step Verification is on; work and school accounts may not have them),
signs in once to check it, and reads that account's All Mail, sent mail included, with
Gmail's own threads and labels. Add as many accounts as you like, one at a time; each
keeps its own password, encrypted in the database, and everything above (names, bulk
mail, drafts, stopping, deleting) works the same. In a terminal:
`memoreei mail add you@gmail.com --app-password`. memoreei only reads: nothing is marked
read, moved or sent. Mail deleted in Gmail is marked here as Apple Mail's is. Changing
your Google password revokes App Passwords; the account's line then says to add it again.
Linux (Thunderbird) is next.

**Another memoreei** can send its messages here, so a server (or Memoreei Cloud) can hold
everything your laptops and desktops read, and answer while they're shut. On this one,
choose *Add another memoreei* under Sources (or run `memoreei sources invite`): you get
an address, good for ten minutes, and a code. On the one with the messages, paste the
address under *Send to another memoreei* (or run `memoreei sources add-to <address>`),
check that it shows the same code, and approve it there. From then on it sends whatever
is new after each sync, with the embeddings, and catches up after sleep. It only ever
sends: it needs no open port or public address of its own, just a way to reach this one
(the LAN, or this one's Memoreei Cloud or HTTPS address). The key it's given can push
here and do nothing else.

Everything goes by default, sources added later included; *What goes* on the sending
side keeps one back (work Slack, say), and unticking it deletes it here. Every message
remembers which memoreei first read it, so memoreeis can send in a chain or both ways
(A to B to C, or A and B to each other) and each still holds every message once. A message
deleted in memoreei is deleted from every memoreei it went to. Either side can end it:
*Stop* on the sending side, or *Remove* here, which also deletes what it sent (or
`memoreei sources end <id> [--keep]`). Search results say which memoreei a copy came through.

### Attachments

Photos, videos, voice notes and files that come with messages can be kept too, and the
words in them made searchable: tick **Keep attachments** beside a source on the
**Sources** page (or the box for every source), or `memoreei attachments on imessage`
(`whatsapp`, `signal`, `email`, `all`). For each one:

- **a copy is kept** inside `memoreei.db`, encrypted like everything else, so it outlives
  the app deleting it or iCloud offloading it (`memoreei attachments save <id> <path>`
  writes it back out). Files over `MEMOREEI_ATTACHMENTS_MAX_MB` (100) are read but not kept.
- **its words are found**, on this computer: the text of PDFs, Word, PowerPoint, Excel,
  OpenDocument, Pages and text files; the text in photos and scanned pages, by the
  system's own OCR (Apple's Vision on a Mac, Windows' OCR, Tesseract on Linux); and what
  is said in videos, voice notes and audio, by Whisper (`MEMOREEI_TRANSCRIBE_MODEL`:
  `base` by default, downloaded once, about 145 MB; `tiny`, `small`, `medium`, or `off`).
- **they join the chat** as messages from whoever sent them, like
  `Hans: [Photo: IMG_2041.HEIC]` followed by the words in it, so a search finds them and
  `get_context` shows what was said around them. A message the app deletes takes its
  attachments with it, the same way the message itself is marked or mirrored.

Turning a source on reads its history too, newest first, in the background after each
sync; a big Messages history takes a while (`memoreei attachments` shows how far it has
got, `memoreei attachments read` reads in the foreground). Turning it off stops reading;
what was kept stays. Apple Notes' attachments aren't read yet.

**Live** sources sync incrementally, fetching only what's new. **Imports** are
remembered: `memoreei sync` re-reads a file when it changes.

Set up live sources with `memoreei setup` (or `memoreei setup gmail` for one), and import
with `memoreei import …`. `memoreei import --help` lists the formats.

---

## MCP tools

| Tool | Does | Network |
|---|---|:---:|
| `search_memoreei` | hybrid search, narrowed by `participant`, `participant_scope`, `source`, `after`, `before`, and ranked by `weights` | ✅ |
| `get_context` | the messages before and after a search result, in its chat | ✅ |
| `list_sources` | the most-messaged people (with their chats) and group chats; `name` finds anyone | ✅ |
| `sync` | refresh everything configured on the server; no arguments | ✅ |
| `add_memoreei` | store a note | — |
| `sync_discord`, `_telegram`, `_matrix`, `_slack`, `_email`, `_mastodon`, `_imessage`, `_whatsapp`, `_signal` | sync one connector | — |
| `sync_all`, `refresh_memoreei` | sync every configured connector, without import files | — |
| `import_discord_package`, `import_messenger`, `import_instagram`, `import_sms_backup`, `import_json_file`, `import_csv_file` | import an export file | — |
| `import_contacts_vcf`, `sync_contacts` | names for phone numbers, from a vCard or macOS Contacts | — |

A local (stdio) client gets all of them. Each tool's parameters are in its MCP
description, which your client shows it, and the server sends a short set of
instructions on how to use them.

**Finding people.** `participant` takes a name, part of one (`"Jane"`, `"jan do"`) or a
phone number in any format, and finds that person on every app: iMessage stores a
number, WhatsApp and Signal a name, and the two are joined through your contacts and
the number each WhatsApp or Signal message came from. People who only share a name
are never merged; a name that fits several people searches all of them and says so in
the result's `note`. `participant_scope` decides how much: `conversation` (the default)
is what they wrote anywhere plus both sides of your one-to-one chats, `sent` only what
they wrote, `any_chat` every chat they're in. `me` is you, as is your own name.

Every filter narrows the search before anything is ranked, so a filtered search
returns the best matches among those messages. A search returns `results`, plus
`people` when you named one and a `note` whenever there's something to explain, such
as a name that fits several people or why nothing came back.

**Ranking by kind of source.** `weights` lets a search count some sources more or less:
`{"email": 1}` ranks mail like chats, `{"email:you@example.com": 0}` leaves one account
out. A key is a kind of source, an account or chat, or one source, and the most specific
one wins; `bulk` is newsletters and other bulk mail, on top of its source's weight. 1 is
normal, 0 leaves it out, 2 is the most. By default email is 0.95 and bulk mail 0.75, so
mail ranks a little below an equally good chat message. Weights last for one search
only; nothing is remembered between requests. The result's `weights_applied` lists
what was used.

---

## CLI

```bash
memoreei setup [connector]          # configure connectors; offers the first API key
memoreei serve                      # stdio, for a local client
memoreei serve --http [--port 3679] [--tls-cert … --tls-key …]
memoreei open                       # the dashboard, starting Memoreei if needed
memoreei admin-url [--page connections]   # a one-time dashboard sign-in link
memoreei stay-awake on|off          # hold off sleep on AC power while chatbots can reach it
memoreei admin password | remote on|off | status | reset   # the dashboard from anywhere
memoreei admin sso set … | off                              # or sign in to it by SSO
memoreei key create | list | revoke <name>
memoreei service install | status | logs | uninstall | grant-access
memoreei status                     # message counts, sources, last sync times
memoreei config                     # settings, tokens masked
memoreei sync [source]              # everything, or one of discord, telegram, matrix,
                                    #   slack, email, mastodon, imessage, whatsapp,
                                    #   signal, mail
memoreei search "printer issue" --limit 5 --person "Jane" --after 2026-01-01
memoreei import sms backup.xml      # also discord-package, messenger, instagram,
                                    #   json, csv, contacts
memoreei import list | forget <id>  # the files `sync` re-reads
memoreei mail                       # email accounts: those read, and Apple Mail's others
memoreei mail add <address> | remove <address> [--delete-mail] | set <address> [--label …] [--no-bulk] [--drafts]
memoreei sources invite             # let another memoreei send its messages here
memoreei sources add-to <address>   # send this one's messages to another
memoreei sources list | push | end <id> | exclude <id> <platform> | include <id> <platform>
```

Every command takes `--home <dir>`, and `--help`.

---

## How search works

Every query runs two searches at once, and fuses them:

```
"that weird API rate limit issue"
   ├─▶ keyword (SQLite FTS5, BM25)   matches "API", "rate", "limit"
   └─▶ vector (cosine similarity)    matches "throttling", "429 errors", "backoff"
          │
          ▼
   Reciprocal Rank Fusion: score = Σ 1 / (60 + rank)
```

Results that both searches found rise to the top; results only one found still count.
RRF works on ranks, so the two scores never need to agree on a scale.

The default embedding model is `BAAI/bge-small-en-v1.5` via FastEmbed: 384 dimensions,
about 67 MB of ONNX, fully offline. `EMBEDDING_PROVIDER=openai` swaps in OpenAI's.

---

## Configuration

`memoreei setup` and the dashboard write settings to `config.env` and tokens and
passwords into the encrypted database; [`.env.example`](.env.example) lists every setting
for editing by hand. A secret typed into `config.env` by hand works too: at the next start
it moves into the database and out of the file. The environment wins over a `.env` in
the current directory, which wins over `config.env` and the database.

| Variable | Default | |
|---|---|---|
| `MEMOREEI_HOME` | per platform, [above](#install) | holds `config.env`, `memoreei.db` and `memoreei.key` |
| `MEMOREEI_DB_PATH` | `$MEMOREEI_HOME/memoreei.db` | |
| `MEMOREEI_DB_KEY` | — | the database's key, 64 hex characters, in place of the [usual places](#privacy): for containers |
| `EMBEDDING_PROVIDER` | `fastembed` | or `openai`, with `OPENAI_API_KEY` |
| `MEMOREEI_EMBED_THREADS` | half the cores | how many cores fastembed may use while it reads new messages in |
| `AUTO_SYNC` | `false` | sync in the background while the server runs |
| `AUTO_SYNC_INTERVAL` | `300` | seconds |
| `MEMOREEI_HOST` | `0.0.0.0` | network server address |
| `MEMOREEI_PORT` | `3679` | network server port |
| `MEMOREEI_PUBLIC_URL` | — | the URL `key create` prints, e.g. behind a proxy |
| `MEMOREEI_TLS_CERT`, `MEMOREEI_TLS_KEY` | — | serve HTTPS directly |
| `MEMOREEI_ME` | your account's full name | names, numbers or addresses that mean you, comma-separated |
| `MEMOREEI_MIRROR_DELETIONS` | — | apps whose deletions memoreei follows rather than keeping and marking: `signal`, `imessage`, `whatsapp`, `matrix`, comma-separated, or `all` ([why](#sources)) |
| `MEMOREEI_ATTACHMENTS` | — | sources whose [attachments](#attachments) are kept and read: `imessage`, `whatsapp`, `signal`, `email`, comma-separated, or `all` |
| `MEMOREEI_ATTACHMENTS_MAX_MB` | `100` | the biggest file a copy is kept of; bigger ones are still read |
| `MEMOREEI_TRANSCRIBE_MODEL` | `base` | Whisper model for videos and voice notes: `tiny`, `base`, `small`, `medium`, or `off` |
| `MEMOREEI_TESSERACT` | `tesseract` on `PATH` | the OCR command on Linux |
| `MEMOREEI_SSO_ISSUER`, `MEMOREEI_SSO_CLIENT_ID`, `MEMOREEI_SSO_CLIENT_SECRET`, `MEMOREEI_SSO_ALLOW`, `MEMOREEI_SSO_NAME` | — | the dashboard's [sign-in by SSO](#sign-in-by-sso), in place of a password; the secret is kept in the database |

Connector settings:

| Connector | Variables |
|---|---|
| Discord | `DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (positive for a DM, negative for a group) |
| Matrix | `MATRIX_HOMESERVER`, `MATRIX_ACCESS_TOKEN`, `MATRIX_ROOM_ID` |
| Slack | `SLACK_BOT_TOKEN` (scopes `channels:history`, `users:read`), `SLACK_CHANNEL_ID` |
| Gmail | `GMAIL_EMAIL`, `GMAIL_APP_PASSWORD` ([an app password](https://myaccount.google.com/apppasswords)) |
| Mastodon | `MASTODON_INSTANCE` (default `https://mastodon.social`), `MASTODON_HASHTAG`, `MASTODON_ACCESS_TOKEN` |
| iMessage | `IMESSAGE_DB_PATH` (default `~/Library/Messages/chat.db`) |
| WhatsApp | `WHATSAPP_DB_PATH` (default WhatsApp for Mac's, `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite`) |
| Apple Notes | `NOTES_DB_PATH` (default `~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite`) |
| Signal | `SIGNAL_DB_KEY`, written by *Connect*; `SIGNAL_DIR` if Signal Desktop's data isn't in its usual place |

The tokens, passwords and Signal's key in that table (and `OPENAI_API_KEY`) are kept in
the database, not in `config.env`. API keys aren't settings at all: they live in the
database, hashed.

---

## Privacy

- Everything is stored in one database on your machine, **always encrypted**
  (SQLCipher, AES-256): a copy of `memoreei.db` (a backup, a synced folder, a lost
  laptop) is unreadable without its key. The sources' tokens and passwords are inside
  it too. The home directory is readable only by you, and `config.env` is mode 600.
- The key is 256 random bits, made on first start and kept in GNOME Keyring or KWallet
  on a Linux desktop, and otherwise in `memoreei.key` beside the database (mode 600):
  on a Mac (until Memoreei.app has a Developer ID, the Keychain would ask for your
  password after every update), on a headless Linux box, and elsewhere.
  `memoreei config` says which; in the keyring it is "Memoreei database key". **Back it
  up with the database**: without the key, a backup of `memoreei.db` is noise.
- A database from an earlier memoreei is encrypted on its first start (about 7 seconds
  for 150,000 messages). The old file's blocks are freed, not overwritten.
- The default search model runs offline. No telemetry, no analytics, no cloud.
  Attachments are read on this computer too: the OCR is the system's own, and the
  speech model is downloaded once from Hugging Face, the first time it's needed.
- Network traffic happens only when you ask for it: live connectors call their own
  services, and `EMBEDDING_PROVIDER=openai` sends message text to OpenAI.
- The network server is off until you start it, never runs without a key, and stores
  only hashes of its keys. Over the network it can search, not add or read files.

---

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) covers building from source, running the tests and
adding a connector.

## License

MIT
