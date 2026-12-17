from __future__ import annotations

import asyncio
import json
import textwrap
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, AsyncIterator, Optional

import typer

from memoreei.catalog import CONNECTORS as _CONNECTORS
from memoreei.catalog import is_connector_configured as _is_connector_configured
from memoreei.catalog import parse_env_vars as _parse_env_vars
from memoreei.catalog import read_env_lines as _read_env_lines

if TYPE_CHECKING:
    from memoreei.storage.database import Database
    from memoreei.tools.memory_tools import MemoryTools

app = typer.Typer(help="Memoreei — personal memory MCP server CLI", invoke_without_command=True)
import_app = typer.Typer(help="Import data from various sources")
service_app = typer.Typer(help="Manage the Memoreei background service (macOS launchd, Linux systemd)")
key_app = typer.Typer(help="Manage API keys for the network server")
cloud_app = typer.Typer(help="Memoreei Cloud: use this memoreei from Claude.ai, ChatGPT and agents")
chatbots_app = typer.Typer(help="Chatbots and agents signed in to this memoreei: approve, list, remove")
sources_app = typer.Typer(help="Other memoreeis as sources: one sends its messages to another")
mail_app = typer.Typer(help="Email accounts, read from the mail app on this computer (Apple Mail)")
admin_app = typer.Typer(help="The dashboard's password or SSO, and whether it answers away from this computer")
sso_app = typer.Typer(help="Sign in to the dashboard by SSO (OpenID Connect), in place of the password and 2FA")
app.add_typer(import_app, name="import")
app.add_typer(admin_app, name="admin")
admin_app.add_typer(sso_app, name="sso")
app.add_typer(service_app, name="service")
app.add_typer(key_app, name="key")
app.add_typer(cloud_app, name="cloud")
app.add_typer(chatbots_app, name="chatbots")
app.add_typer(sources_app, name="sources")
app.add_typer(mail_app, name="mail")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    home: Optional[str] = typer.Option(
        None,
        "--home",
        help="Memoreei's home directory, holding config.env and memoreei.db "
        "(default: $MEMOREEI_HOME, else ~/Library/Application Support/Memoreei on macOS, "
        "~/.local/share/memoreei on Linux, ~/.memoreei elsewhere)",
    ),
    version: bool = typer.Option(False, "--version", help="Print the version and exit."),
) -> None:
    """Memoreei — personal memory MCP server CLI."""
    from memoreei.config import set_home

    if version:
        from memoreei import __version__

        typer.echo(f"memoreei {__version__}")
        raise typer.Exit()
    if home:
        set_home(home)
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@asynccontextmanager
async def _open_tools() -> AsyncIterator["MemoryTools"]:
    """Open the configured database with the configured embedder, and close it after."""
    from memoreei.config import get_config
    from memoreei.search.embeddings import get_provider
    from memoreei.storage.database import Database
    from memoreei.tools.memory_tools import MemoryTools

    db = Database(db_path=get_config().db_path)
    await db.connect()
    try:
        yield MemoryTools(db=db, embedder=get_provider())
    finally:
        await db.close()


@asynccontextmanager
async def _open_db() -> AsyncIterator["Database"]:
    """Open the configured database without loading an embedding model."""
    from memoreei.config import get_config
    from memoreei.storage.database import Database

    db = Database(db_path=get_config().db_path)
    await db.connect()
    try:
        yield db
    finally:
        await db.close()


@app.command()
def serve(
    http: bool = typer.Option(
        False, "--http", help="Serve over the network (Streamable HTTP at /mcp) instead of stdio"
    ),
    host: Optional[str] = typer.Option(None, "--host", help="Address to bind (default: 0.0.0.0)"),
    port: Optional[int] = typer.Option(None, "--port", help="Port to listen on (default: 3679)"),
    tls_cert: Optional[str] = typer.Option(None, "--tls-cert", help="TLS certificate (PEM) for HTTPS"),
    tls_key: Optional[str] = typer.Option(None, "--tls-key", help="TLS private key (PEM) for HTTPS"),
) -> None:
    """Start the MCP server: stdio for a local client, or --http for the network."""
    import sys

    if not http:
        from memoreei.server import mcp

        mcp.run(transport="stdio")
        return

    import logging

    import uvicorn

    from memoreei.auth import KeyStore
    from memoreei.config import get_config
    from memoreei.server import _get_db, build_http_app

    cfg = get_config()
    host = host or cfg.host
    port = port or cfg.port
    tls_cert = tls_cert or cfg.tls_cert
    tls_key = tls_key or cfg.tls_key
    if bool(tls_cert) != bool(tls_key):
        typer.echo("--tls-cert and --tls-key go together; give both or neither.", err=True)
        raise typer.Exit(2)

    async def _key_names() -> list[str]:
        async with _open_db() as db:
            return [k["name"] for k in await db.list_api_keys()]

    from memoreei.service._port import describe_holder, port_free

    if not port_free(host, port):
        from memoreei.config import config_env_path

        typer.echo(
            f"memoreei: port {port} is in use by {describe_holder(port)}, so this one won't "
            f"start. To run on another port, set MEMOREEI_PORT in {config_env_path()} "
            "(and give clients the new port).",
            err=True,
        )
        raise typer.Exit(75)  # the shipped unit doesn't restart on 75: waiting won't free it

    names = asyncio.run(_key_names())
    if not names:
        # Still no way in without a key: /mcp refuses everything until one exists. The
        # server starts anyway so the dashboard can be where the first key is made.
        typer.echo(
            "memoreei: no API keys yet, so every client is refused. Create one in the "
            "dashboard, or: memoreei key create <name>",
            err=True,
        )

    if sys.platform == "darwin" and cfg.imessage_db_path:
        from memoreei.service import _macos_access as fda

        if fda.can_read_messages(cfg.imessage_db_path):
            typer.echo(fda.ACCESS_OK, err=True)
        else:
            typer.echo(
                f"{fda.ACCESS_MISSING}. iMessage sync will fail until it's granted: "
                f"{fda.how_to_grant()}",
                err=True,
            )

    store: KeyStore | None = None

    async def verify(key: str) -> str | None:
        nonlocal store
        if store is None:
            store = KeyStore(await _get_db())
        return await store.verify(key)

    # One plain line per event, for log files and grep. force=True replaces the Rich
    # handler the SDK installs, which wraps lines to the terminal width.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )
    logging.getLogger("mcp").setLevel(logging.WARNING)  # per-request chatter
    scheme = "https" if tls_cert else "http"
    typer.echo(
        f"memoreei: serving {scheme}://{host}:{port}/mcp for {len(names)} key(s): {', '.join(names)}",
        err=True,
    )
    typer.echo(
        f"memoreei: dashboard at {scheme}://localhost:{port}/admin/ "
        "(sign in with the link from: memoreei admin-url)",
        err=True,
    )
    _exit_with_parent()
    # This process's own links (the dashboard's invitations, its addresses) and other
    # processes' (admin-url, sources invite) then name the port it really listens on.
    from memoreei.config import record_serving

    cfg.host, cfg.port, cfg.tls_cert, cfg.tls_key = host, port, tls_cert, tls_key
    record_serving(host, port, bool(tls_cert))
    uvicorn.run(
        build_http_app(verify),
        host=host,
        port=port,
        ssl_certfile=tls_cert,
        ssl_keyfile=tls_key,
        access_log=False,  # the auth middleware logs each request with its key's name
        log_level="info",
    )


def _exit_with_parent() -> None:
    """Under the Memoreei app, stop when the app does, even if it crashed.

    The app sets MEMOREEI_PARENT_PID. Were the server to outlive it, it would hold the
    port and the app's next start would find it taken. The Windows app also sets
    MEMOREEI_STOP_FILE and creates that file to ask for a clean stop: Windows has no
    SIGTERM to send a process without a console.
    """
    import os
    import threading
    import time

    parent = os.environ.get("MEMOREEI_PARENT_PID")
    if not parent or not parent.isdigit():
        return
    stop_file = os.environ.get("MEMOREEI_STOP_FILE")

    from memoreei.config import pid_alive, stop_self

    def say(text: str) -> None:
        try:
            typer.echo(text, err=True)
        except (OSError, ValueError):
            pass  # stderr was the app's pipe, and went with it: stop anyway

    def watch() -> None:
        # Windows never re-parents an orphan, so there the parent's own death is the sign.
        while os.getppid() == int(parent) and pid_alive(int(parent)):
            if stop_file and os.path.exists(stop_file):
                say("memoreei: the Memoreei app asked the server to stop")
                stop_self()
                return
            time.sleep(1 if stop_file else 2)
        say("memoreei: the Memoreei app has gone; stopping")
        stop_self()

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


@app.command()
def status() -> None:
    """Show DB stats: message counts, sources, last sync times."""

    async def _run() -> None:
        from memoreei.config import get_config

        cfg = get_config()
        async with _open_db() as db:
            sources = await db.list_sources()
        total = sum(sources.values())

        typer.echo(f"DB: {cfg.db_path}")
        typer.echo(f"Total messages: {total}")
        typer.echo(f"Embedding provider: {cfg.embedding_provider}")
        typer.echo("")
        typer.echo("Sources:")
        if sources:
            for name, count in sources.items():
                typer.echo(f"  {name:40s}  {count:>6} messages")
        else:
            typer.echo("  (none)")

        typer.echo("")
        typer.echo(f"Configured connectors: {cfg.configured_connectors() or ['(none)']}")

    asyncio.run(_run())


@app.command()
def sync(
    source: Optional[str] = typer.Argument(
        None,
        help="Source to sync (discord, telegram, matrix, slack, email, mastodon, imessage, whatsapp, notes, signal). "
        "Omit to sync every configured source and re-read changed import files.",
    ),
) -> None:
    """Sync one source, or everything configured here plus registered import files."""
    import time as _time

    async def _sync_one(manager: "SyncManager", src: str, tools: "MemoryTools") -> tuple[int, float]:
        typer.echo(f"  Syncing {src}...", nl=False)
        t0 = _time.monotonic()
        try:
            count = await manager.sync_source(src, tools)
        except Exception as exc:
            elapsed = _time.monotonic() - t0
            typer.echo(f"\r  ✗ {src}: error ({elapsed:.1f}s) — {exc}")
            return 0, elapsed
        elapsed = _time.monotonic() - t0
        typer.echo(f"\r  ✓ {src}: {count} messages ({elapsed:.1f}s)")
        return count, elapsed

    async def _run() -> None:
        from memoreei.config import get_config
        from memoreei.search.embeddings import get_provider
        from memoreei.storage.database import Database
        from memoreei.sync_manager import SyncManager
        from memoreei.tools.memory_tools import MemoryTools

        cfg = get_config()
        db = Database(db_path=cfg.db_path)
        await db.connect()
        embedder = get_provider()
        tools = MemoryTools(db=db, embedder=embedder)
        manager = SyncManager()

        if source:
            typer.echo(f"Syncing {source}...")
            t0 = _time.monotonic()
            count = await manager.sync_source(source, tools)
            elapsed = _time.monotonic() - t0
            typer.echo(f"✓ {source}: {count} messages ({elapsed:.1f}s)")
        else:
            from memoreei.imports import resync_imports

            configured = cfg.configured_connectors()
            registered = await db.list_imports()
            if not configured and not registered:
                typer.echo("Nothing to sync. Run 'memoreei setup' or 'memoreei import …' first.")
                await db.close()
                return
            total = 0
            total_time = 0.0
            if configured:
                typer.echo(f"Syncing {len(configured)} connector(s): {', '.join(configured)}\n")
                for src in configured:
                    count, elapsed = await _sync_one(manager, src, tools)
                    total += count
                    total_time += elapsed
            if registered:
                typer.echo(f"\nChecking {len(registered)} registered import(s)\n")
                for item in await resync_imports(tools):
                    label = f"#{item['id']} {item['kind']} {item['file']}"
                    if item["status"] == "imported":
                        typer.echo(f"  ✓ {label}: {item['new']} new")
                        total += item["new"]
                    elif item["status"] == "unchanged":
                        typer.echo(f"  · {label}: unchanged")
                    elif item["status"] == "missing":
                        typer.echo(f"  ✗ {label}: file missing")
                    else:
                        typer.echo(f"  ✗ {label}: {item.get('error')}")
            typer.echo(f"\nDone: {total} new messages ({total_time:.1f}s)")

        await db.close()

    asyncio.run(_run())


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query"),
    limit: int = typer.Option(10, "--limit", "-n", help="Number of results"),
    source: Optional[str] = typer.Option(None, "--source", "-s", help="A platform (imessage, whatsapp, …) or a source id"),
    person: Optional[str] = typer.Option(None, "--person", "-p", help="A name, part of one, or a phone number"),
    scope: str = typer.Option("conversation", "--scope", help="sent, conversation or any_chat"),
    after: Optional[str] = typer.Option(None, "--after", help="On or after this date (YYYY-MM-DD)"),
    before: Optional[str] = typer.Option(None, "--before", help="On or before this date (YYYY-MM-DD)"),
) -> None:
    """Search your memoreeis from the CLI."""

    async def _run() -> None:
        async with _open_tools() as tools:
            try:
                found = await tools.search_memoreei(
                    query=query, limit=limit, source=source, participant=person,
                    participant_scope=scope, after=after, before=before,
                )
            except ValueError as e:
                typer.echo(str(e), err=True)
                raise typer.Exit(2)
        if found.get("people") and len(found["people"]) > 1:
            typer.echo("People: " + ", ".join(p["name"] for p in found["people"]))
        if found.get("note"):
            typer.echo(found["note"])
        if not found["results"]:
            typer.echo("No results found.")
            return

        for i, r in enumerate(found["results"], 1):
            mark = f"  [{r['mark']}]" if r.get("mark") else ""
            typer.echo(f"\n[{i}] {r['date']}  {r['chat']} ({r['platform']}){mark}")
            typer.echo(textwrap.indent(r['content'][:200], "    "))

    asyncio.run(_run())


@service_app.command(name="install")
def service_install(
    port: Optional[int] = typer.Option(None, "--port", help="Port for the network server (default: 3679)"),
) -> None:
    """Install and start the network server as a background service (macOS launchd, Linux systemd)."""
    import sys
    from pathlib import Path
    from memoreei.config import config_env_path, get_config
    from memoreei.service._detect import get_backend

    from memoreei.service._systemd import bundle_root

    backend = get_backend()  # platform guard — exits early on unsupported OS

    env_path = config_env_path().resolve()
    # The packaged server starts without one: its dashboard is where setup happens.
    if not env_path.exists() and not bundle_root():
        typer.echo(f"No config at {env_path}. Run 'memoreei setup' first.")
        raise typer.Exit(1)

    memoreei_bin = str(Path(sys.executable).parent / "memoreei")
    backend.install(memoreei_bin, env_path, port or get_config().port)

    if sys.platform == "darwin" and get_config().imessage_db_path:
        typer.echo("  iMessage needs Full Disk Access, granted once in System Settings.")
        if sys.stdin.isatty() and typer.confirm("  Walk through it now?", default=True):
            _grant_full_disk_access()
        else:
            typer.echo("  Any time: memoreei service grant-access\n")


def _grant_full_disk_access() -> None:
    """Guide the user through Full Disk Access with dialogs, then check it worked."""
    import os
    import subprocess
    from memoreei.service import _macos_access as fda
    from memoreei.service._launchd import _LABEL, _launchd_paths

    target = fda.binary_needing_access()
    name = fda.display_name(target)
    typer.echo(f"\n  Full Disk Access is needed for:\n    {target}\n")
    typer.echo("  " + fda.instructions(name).replace("\n\n", "\n  ") + "\n")

    choice = fda.dialog(fda.instructions(name), ["Cancel", "Open Settings"], "Open Settings")
    if choice == "Cancel":
        raise typer.Exit(1)
    fda.open_full_disk_access(target)
    if choice is None:
        # No dialogs possible (e.g. over SSH): the windows may still open on the Mac's screen.
        typer.echo("  Opened System Settings and Finder on the Mac's screen.")
        typer.echo("  When it's done, restart the service: memoreei service install\n")
        return

    _, plist_path, log_path = _launchd_paths()
    while True:
        done = fda.dialog(
            f"When \u201c{name}\u201d is in the Full Disk Access list and switched on, click "
            "Done. Memoreei will restart and check that it can read your messages.",
            ["Cancel", "Done"],
            "Done",
        )
        if done != "Done":
            raise typer.Exit(1)
        if not plist_path.exists():
            typer.echo("  ✓ Granted. Now start the service: memoreei service install\n")
            return
        offset = log_path.stat().st_size if log_path.exists() else 0
        subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{_LABEL}"], capture_output=True
        )
        typer.echo("  Restarting the service and checking…")
        ok = fda.wait_for_startup_report(log_path, offset)
        if ok:
            typer.echo("  ✓ Memoreei can read your messages.\n")
            fda.dialog("All set: Memoreei can read your messages.", ["OK"], "OK")
            return
        if ok is None:
            typer.echo("  Couldn't tell whether it worked. Check: memoreei service logs\n")
            return
        typer.echo(f"  ✗ Still no access. Is \u201c{name}\u201d in the list and switched on?")
        again = fda.dialog(
            f"Memoreei still can't read your messages.\n\nCheck that \u201c{name}\u201d is "
            "in the Full Disk Access list and its switch is on. If it's there, try switching "
            "it off and on again.",
            ["Cancel", "Try Again"],
            "Try Again",
            icon="caution",
        )
        if again != "Try Again":
            raise typer.Exit(1)
        fda.open_full_disk_access(target)


@service_app.command(name="grant-access")
def service_grant_access() -> None:
    """macOS: walk through granting Full Disk Access, which iMessage needs, and check it."""
    import sys

    if sys.platform != "darwin":
        typer.echo("Full Disk Access is a macOS setting; nothing to do here.")
        raise typer.Exit(0)
    _grant_full_disk_access()


@service_app.command(name="uninstall")
def service_uninstall() -> None:
    """Stop and remove the Memoreei background service."""
    from memoreei.service._detect import get_backend

    get_backend().uninstall()


@service_app.command(name="status")
def service_status() -> None:
    """Show whether the Memoreei service is running."""
    from memoreei.service._detect import get_backend

    get_backend().status()


@service_app.command(name="logs")
def service_logs(
    follow: bool = typer.Option(True, "--follow/--no-follow", help="Follow the log"),
    lines: int = typer.Option(50, "--lines", "-n", help="Number of lines to show"),
) -> None:
    """Tail the service log (macOS) or stream journald (Linux)."""
    from memoreei.service._detect import get_backend

    get_backend().logs(follow=follow, lines=lines)


def _run_import(kind: str, path: str, options: Optional[dict] = None) -> None:
    """Import a file, register it for `memoreei sync`, and print the result."""
    from memoreei.imports import import_and_register

    async def _run() -> dict:
        async with _open_tools() as tools:
            return await import_and_register(tools, kind, path, options)

    result = asyncio.run(_run())
    typer.echo(json.dumps(result, indent=2))
    if "error" in result:
        raise typer.Exit(1)


@import_app.command(name="sms")
def import_sms(
    file: str = typer.Argument(..., help="Path to SMS Backup & Restore .xml file"),
) -> None:
    """Import SMS/MMS messages from an Android SMS Backup & Restore XML file."""
    _run_import("sms", file)


@import_app.command(name="discord-package")
def import_discord_package(
    path: str = typer.Argument(..., help="Path to extracted Discord data package folder or ZIP file"),
) -> None:
    """Import a Discord Data Package (GDPR export) — all channels, DMs, servers.

    Request your data at Discord Settings > Privacy & Safety > Request All of My Data.
    """
    _run_import("discord-package", path)


@import_app.command(name="messenger")
def import_messenger(
    path: str = typer.Argument(..., help="Path to the extracted Messenger data folder"),
) -> None:
    """Import Facebook Messenger messages from a data download (JSON format)."""
    _run_import("messenger", path)


@import_app.command(name="instagram")
def import_instagram(
    path: str = typer.Argument(..., help="Path to the extracted Instagram data folder"),
) -> None:
    """Import Instagram DMs from a data download (JSON format)."""
    _run_import("instagram", path)


@import_app.command(name="json")
def import_json(
    file: str = typer.Argument(..., help="Path to a JSON or JSON-lines file"),
    content_field: str = typer.Option(..., "--content-field", help="Field holding the message text"),
    sender_field: str = typer.Option("", "--sender-field", help="Field holding the sender name"),
    timestamp_field: str = typer.Option("", "--timestamp-field", help="Field holding the timestamp"),
    source_label: str = typer.Option("json-import", "--source-label", help="Label for the imported messages"),
) -> None:
    """Import messages from any JSON file, given its field names."""
    _run_import(
        "json",
        file,
        {
            "content_field": content_field,
            "sender_field": sender_field,
            "timestamp_field": timestamp_field,
            "source_label": source_label,
        },
    )


@import_app.command(name="csv")
def import_csv(
    file: str = typer.Argument(..., help="Path to a CSV, TSV or other delimited file"),
    content_column: str = typer.Option(..., "--content-column", help="Column holding the message text"),
    sender_column: str = typer.Option("", "--sender-column", help="Column holding the sender name"),
    timestamp_column: str = typer.Option("", "--timestamp-column", help="Column holding the timestamp"),
    source_label: str = typer.Option("csv-import", "--source-label", help="Label for the imported messages"),
) -> None:
    """Import messages from any CSV file, given its column names."""
    _run_import(
        "csv",
        file,
        {
            "content_column": content_column,
            "sender_column": sender_column,
            "timestamp_column": timestamp_column,
            "source_label": source_label,
        },
    )


@import_app.command(name="contacts")
def import_contacts(
    file: str = typer.Argument(..., help="Path to a .vcf vCard file"),
) -> None:
    """Import contacts from a vCard (.vcf) file to resolve phone numbers to names.

    Export from macOS Contacts: File → Export → Export vCard.
    """
    _run_import("contacts-vcf", file)


def _fmt_time(ts: Optional[float]) -> str:
    import datetime as _dt

    if not ts:
        return "never"
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


@import_app.command(name="list")
def import_list() -> None:
    """List the import files that `memoreei sync` re-reads when they change."""

    async def _run() -> list[dict]:
        async with _open_db() as db:
            return await db.list_imports()

    entries = asyncio.run(_run())
    if not entries:
        typer.echo("No registered imports. Each 'memoreei import …' adds one.")
        return
    typer.echo(f"  {'ID':>4}  {'KIND':16}  {'LAST SYNCED':16}  PATH")
    for e in entries:
        typer.echo(f"  {e['id']:>4}  {e['kind']:16}  {_fmt_time(e['last_synced_at']):16}  {e['path']}")


@import_app.command(name="forget")
def import_forget(
    import_id: int = typer.Argument(..., help="ID from 'memoreei import list'"),
) -> None:
    """Stop re-reading an import file on sync. Messages already imported stay."""

    async def _run() -> bool:
        async with _open_db() as db:
            return await db.forget_import(import_id)

    if not asyncio.run(_run()):
        typer.echo(f"No registered import with ID {import_id}.")
        raise typer.Exit(1)
    typer.echo(f"  ✓ Forgot import #{import_id}.")


# ── API keys ────────────────────────────────────────────────────────────────


def _create_key(name: str) -> None:
    """Create a key and print it, once, with ready-to-paste client config."""
    from memoreei.auth import KEY_NAME_RE, client_config_text, generate_key, hash_key, server_urls
    from memoreei.config import get_config

    if not KEY_NAME_RE.match(name):
        typer.echo("Key names are letters, digits, '.', '_' or '-', up to 64 characters.")
        raise typer.Exit(2)

    key = generate_key()

    async def _run() -> bool:
        async with _open_db() as db:
            return await db.add_api_key(name, hash_key(key))

    if not asyncio.run(_run()):
        typer.echo(f"A key named '{name}' already exists. Pick another name, or revoke it first.")
        raise typer.Exit(1)

    from memoreei.config import listening

    cfg = get_config()
    host, port, tls = listening()
    urls = server_urls(port, cfg.public_url, tls=tls, host=host)
    typer.echo(f"\n  ✓ Created key '{name}'. This is the only time it will be shown:\n")
    typer.echo(f"    {key}\n")
    typer.echo(client_config_text(key, urls, from_public_url=bool(cfg.public_url)))
    typer.echo("")


@key_app.command(name="create")
def key_create(
    name: str = typer.Argument(..., help="A name for the client, e.g. laptop or work-desktop"),
) -> None:
    """Create an API key for one client. Shown once; only its hash is stored."""
    _create_key(name)


@key_app.command(name="list")
def key_list() -> None:
    """List API keys: name, created, last used. Never the keys themselves."""

    async def _run() -> list[dict]:
        async with _open_db() as db:
            return await db.list_api_keys()

    keys = asyncio.run(_run())
    if not keys:
        typer.echo("No API keys yet. Create one: memoreei key create <name>")
        return
    typer.echo(f"  {'NAME':24}  {'CREATED':16}  LAST USED")
    for k in keys:
        typer.echo(f"  {k['name']:24}  {_fmt_time(k['created_at']):16}  {_fmt_time(k['last_used_at'])}")


@key_app.command(name="revoke")
def key_revoke(
    name: str = typer.Argument(..., help="Name of the key to revoke"),
) -> None:
    """Revoke an API key. Clients using it are refused from their next request."""

    async def _run() -> bool:
        async with _open_db() as db:
            return await db.revoke_api_key(name)

    if not asyncio.run(_run()):
        typer.echo(f"No key named '{name}'.")
        raise typer.Exit(1)
    typer.echo(f"  ✓ Revoked '{name}'.")


# ── Memoreei Cloud ───────────────────────────────────────────────────────────


def _has_browser() -> bool:
    import os
    import sys

    return sys.platform in ("darwin", "win32") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@cloud_app.command(name="connect")
def cloud_connect(
    name: Optional[str] = typer.Option(None, "--name", help="What to call this computer on your account"),
    browser: bool = typer.Option(True, "--browser/--no-browser", help="Open the sign-in page here, if there's a browser"),
) -> None:
    """Connect this computer to Memoreei Cloud, for Claude.ai, ChatGPT and agents."""
    from memoreei.cloud.connect import connect
    from memoreei.cloud.service import CloudError
    from memoreei.cloud.state import CloudState

    state = CloudState()
    if state.ready():
        device = state.device()
        assert device is not None
        typer.echo(f"Already connected as {device.hostname}.\n\n  {device.mcp_url}\n")
        typer.echo("That's the address to add in Claude or ChatGPT. To start over: memoreei cloud disconnect")
        return

    def step(what: str, detail: object) -> None:
        if what == "code":
            code = detail  # a DeviceCode
            typer.echo("To connect this computer, sign in to Memoreei Cloud and approve it:\n")
            typer.echo(f"  {code.verification_uri_complete}\n")  # type: ignore[attr-defined]
            typer.echo(f"or go to {code.verification_uri} and enter the code")  # type: ignore[attr-defined]
            typer.echo(f"\n      {typer.style(code.user_code, bold=True)}\n")  # type: ignore[attr-defined]
            typer.echo("Check the page shows this same code. If someone sent you a link to approve, "
                       "don't: it would put their computer on your account.\n")
            if browser and _has_browser():
                import webbrowser

                webbrowser.open(code.verification_uri_complete)  # type: ignore[attr-defined]
            typer.echo("Waiting for you to approve it (Ctrl-C to stop)...")
        elif what == "approved":
            typer.echo(f"  ✓ Approved: this computer is {detail}")
        elif what == "certificate":
            typer.echo("  Getting a certificate for it (about half a minute)...")

    try:
        device = asyncio.run(connect(name, step, state))
    except CloudError as e:
        typer.echo(f"\n  ✗ {e}", err=True)
        raise typer.Exit(1)
    except KeyboardInterrupt:
        typer.echo("\nStopped. Nothing was added.", err=True)
        raise typer.Exit(130)
    typer.echo(f"  ✓ Connected.\n\nAdd this address as a connector in Claude or ChatGPT:\n\n  {device.mcp_url}\n")
    typer.echo("The memoreei service picks this up within a few seconds; if it isn't running, "
               "set it up with: memoreei service install")
    _offer_password()


def _offer_password() -> None:
    """After connecting, suggest a password, for the dashboard from anywhere. Says only."""
    from memoreei.admin.account import AccountStore
    from memoreei.config import get_config

    async def _has() -> bool:
        async with _open_db() as db:
            return await AccountStore(db).has_password()

    if not get_config().password_offer or asyncio.run(_has()):
        return
    typer.echo("\nTo manage memoreei and approve chatbots from anywhere, not just this computer, set a "
               "password (optional):\n\n  memoreei admin password\n  memoreei admin remote on")


@cloud_app.command(name="status")
def cloud_status() -> None:
    """Whether this computer is connected to Memoreei Cloud, and online."""
    import time

    from memoreei.cloud import certs
    from memoreei.cloud.state import CloudState

    state = CloudState()
    device = state.device()
    if device is None:
        typer.echo("Not connected to Memoreei Cloud. To connect: memoreei cloud connect")
        return
    typer.echo(f"Connected as {device.hostname} ({device.name})\n\n  {device.mcp_url}\n")
    if not state.has_certificate():
        typer.echo("No certificate yet, so it can't go online. Run memoreei cloud connect to finish.")
    cert = certs.describe(state)
    if cert:
        typer.echo(f"Certificate: valid until {_fmt_time(cert['not_after'])}, renews from {_fmt_time(cert['renews_at'])}")
    status = state.status()
    from memoreei.cloud import standing

    line = standing.describe(state.billing(), ((status or {}).get("tunnel") or {}).get("state"))
    if line is not None:
        typer.echo(f"Billing: {line.title}. Manage it at {standing.manage_url(device.auth_url)}")
    if not status or time.time() - status.get("written_at", 0) > 180:
        typer.echo("Tunnel: the memoreei service doesn't seem to be running here, so this computer is "
                   "offline. Set it up with: memoreei service install")
        return
    tunnel = status.get("tunnel") or {}
    typer.echo(f"Tunnel: {tunnel.get('state', '?')}: {tunnel.get('message', '')}")
    if status.get("error"):
        typer.echo(f"Problem: {status['error']}")
    if status.get("last_call_at"):
        typer.echo(f"Last call: {_fmt_time(status['last_call_at'])}")
    if (status.get("awake") or {}).get("on"):
        typer.echo(f"Stay awake: {status['awake']['message']}")


@cloud_app.command(name="disconnect")
def cloud_disconnect(
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask first"),
) -> None:
    """Take this computer off your Memoreei Cloud account, and forget it here."""
    from memoreei.cloud.connect import disconnect
    from memoreei.cloud.state import CloudState

    device = CloudState().device()
    if device is not None and not yes:
        typer.confirm(f"Disconnect {device.hostname}? Chatbot connectors using it stop working.", abort=True)
    typer.echo(asyncio.run(disconnect()))


# ── Chatbots (memoreei.oauth) ────────────────────────────────────────────────


def _who(row: dict) -> str:
    if row["self_registered"]:
        return f"{row['client_name']} (it named itself{'; ' + row['client_host'] if row['client_host'] else ''})"
    return f"{row['client_name']} ({row['client_host']})"


@chatbots_app.command(name="list")
def chatbots_list() -> None:
    """Chatbots waiting for your answer, and those connected."""
    from memoreei.oauth.store import OAuthStore, short_id

    async def _run() -> tuple[list[dict], list[dict]]:
        async with _open_db() as db:
            store = OAuthStore(db)
            return await store.waiting(), await store.grants()

    waiting, grants = asyncio.run(_run())
    if waiting:
        typer.echo("Waiting for you (memoreei chatbots approve CODE, or deny CODE):\n")
        for r in waiting:
            typer.echo(f"  {typer.style(r['user_code'], bold=True)}  {_who(r)}"
                       f"{', an agent' if r['kind'] == 'device' else ''}, asked {_fmt_time(r['created_at'])}"
                       f"{' from ' + r['peer'] if r['peer'] else ''}")
        typer.echo("")
    if not grants:
        typer.echo("No chatbots connected." if not waiting else "None connected yet.")
        return
    typer.echo(f"  {'ID':8}  {'CHATBOT':40}  {'CONNECTED':16}  {'LAST USED':16}  CALLS")
    for g in grants:
        typer.echo(f"  {short_id(g['id']):8}  {_who(g)[:40]:40}  {_fmt_time(g['created_at']):16}  "
                   f"{_fmt_time(g['last_used_at']):16}  {g['calls']}")


def _answer(code: str, approve: bool) -> None:
    from memoreei.oauth.store import OAuthStore

    async def _run() -> tuple[dict | None, bool]:
        async with _open_db() as db:
            store = OAuthStore(db)
            row = await store.waiting_by_code(code)
            return row, row is not None and await store.decide(row["id"], approve)

    row, done = asyncio.run(_run())
    if row is None or not done:
        typer.echo(f"Nothing is waiting with the code {code.upper()}. See: memoreei chatbots list")
        raise typer.Exit(1)
    if approve:
        typer.echo(f"  ✓ Approved {_who(row)}. It finishes connecting by itself in a few seconds.")
    else:
        typer.echo(f"  ✓ Denied {_who(row)}.")


@chatbots_app.command(name="approve")
def chatbots_approve(
    code: str = typer.Argument(..., help="The code the chatbot or agent is showing you"),
) -> None:
    """Let a chatbot or agent that's asking use this memoreei. Only one you just asked to connect."""
    _answer(code, True)


@chatbots_app.command(name="deny")
def chatbots_deny(
    code: str = typer.Argument(..., help="The code of the request to turn down"),
) -> None:
    """Turn down a chatbot or agent that's asking."""
    _answer(code, False)


@chatbots_app.command(name="remove")
def chatbots_remove(
    chatbot: str = typer.Argument(..., help="Its ID from memoreei chatbots list"),
) -> None:
    """Cut a chatbot off, at once. It would have to ask again."""
    from memoreei.oauth.store import OAuthStore

    async def _run() -> list[dict]:
        async with _open_db() as db:
            store = OAuthStore(db)
            found = await store.grant_by_prefix(chatbot)
            if len(found) == 1:
                await store.revoke_grant(found[0]["id"], "removed with the CLI")
            return found

    found = asyncio.run(_run())
    if not found:
        typer.echo(f"No connected chatbot has the ID {chatbot}. See: memoreei chatbots list")
        raise typer.Exit(1)
    if len(found) > 1:
        typer.echo(f"More than one chatbot's ID starts {chatbot}; give more of it.")
        raise typer.Exit(1)
    typer.echo(f"  ✓ Removed {_who(found[0])}.")


def _prompt_connector_vars(key: str) -> list[tuple[str, str]]:
    """Prompt the user for a single connector's variables. Returns list of (var, value)."""
    import questionary

    info = _CONNECTORS[key]
    typer.echo(f"\n  {info['name']}\n")
    updates: list[tuple[str, str]] = []

    if info.get("connect"):
        return _connect_signal()

    for var_info in info["vars"]:
        var_name, label, is_secret, hint = var_info[:4]
        var_default: str = var_info[4] if len(var_info) > 4 else ""
        typer.echo(f"  {typer.style(hint, dim=True)}")
        if is_secret:
            value = questionary.password(f"  {label}:").ask()
        else:
            value = questionary.text(f"  {label}:", default=var_default).ask()
        if value is None:
            # User pressed Ctrl-C
            raise typer.Exit(1)
        if value.strip():
            updates.append((var_name, value.strip()))
        typer.echo("")

    return updates


def _connect_signal() -> list[tuple[str, str]]:
    """Read Signal Desktop's key from the keyring now. On a Mac, macOS asks first."""
    from memoreei.connectors.signal import KeyUnavailable, app_present, connect

    if not app_present():
        typer.echo("  Signal Desktop isn't set up on this computer. Install it and link it to your phone first.\n")
        return []
    typer.echo("  Reading Signal Desktop's key from your keyring. If your computer asks, allow it.")
    try:
        key = connect()
    except KeyUnavailable as exc:
        typer.echo(f"  ✗ {exc}\n")
        return []
    typer.echo("  ✓ Signal's database opens.\n")
    return [("SIGNAL_DB_KEY", key)]


def _login_link(page: str | None = None) -> str:
    """A fresh one-time dashboard link, for this home's server, opening *page* (a path
    under /admin, like "connections") or the front page."""
    from memoreei.admin.auth import create_login_token, login_url
    from memoreei.config import listening

    async def _run() -> str:
        async with _open_db() as db:
            return await create_login_token(db)

    _, port, tls = listening()
    next_path = "/admin/" + page.strip("/") if page else None
    return login_url(asyncio.run(_run()), port, tls=tls, next_path=next_path)


def _has_display() -> bool:
    """Whether a browser could open here. macOS and Windows always have one; elsewhere, X or Wayland."""
    import os
    import sys

    return sys.platform in ("darwin", "win32") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _tunnel_hint(port: int) -> str:
    """How to reach a headless machine's loopback-only dashboard from a laptop."""
    import getpass
    import socket

    return (
        "There's no display here, and the dashboard only answers on this computer. From\n"
        "your own computer, forward the port over SSH:\n\n"
        f"  ssh -L {port}:localhost:{port} {getpass.getuser()}@{socket.gethostname()}\n\n"
        "then open this link there, in a browser:\n"
    )


@app.command(name="admin-url")
def admin_url(
    page: str = typer.Option("", "--page", help="Open this page rather than the front one, e.g. connections"),
) -> None:
    """Print a one-time link that signs a browser in to the dashboard.

    The link works once, within five minutes, on the computer the server runs on. With no
    display (a headless server), it also prints the ssh -L that brings the dashboard to
    your own computer.
    """
    from memoreei.admin.auth import LOGIN_TTL
    from memoreei.config import listening

    link = _login_link(page or None)
    if not _has_display():
        typer.echo(_tunnel_hint(listening()[1]), err=True)
    typer.echo(link)
    typer.echo(f"Opens the dashboard once, within {LOGIN_TTL // 60} minutes.", err=True)


@app.command(name="stay-awake")
def stay_awake_cmd(
    switch: str = typer.Argument("", help="on or off; leave out to see how it is"),
) -> None:
    """Keep this computer awake while it's plugged in, so chatbots can reach it.

    Only while something outside this computer can reach memoreei (Memoreei Cloud, or
    your own address). On battery it sleeps as usual, and closing a laptop's lid still
    sleeps it. A running server picks the change up within half a minute.
    """
    from memoreei import awake
    from memoreei.config import save_settings

    if switch.lower() not in ("", "on", "off"):
        typer.echo("  ✗ Say on or off.", err=True)
        raise typer.Exit(2)
    if switch:
        save_settings([(awake.SETTING, "1" if switch.lower() == "on" else "")])
    on = awake.setting_on()
    if switch and on != (switch.lower() == "on"):
        typer.echo(f"  ✗ {awake.SETTING} is set in this shell's environment, which wins over config.env.", err=True)
        raise typer.Exit(1)
    typer.echo(f"  {'✓' if on else '·'} Stay awake while plugged in: {'on' if on else 'off'}.")
    from memoreei.cloud.state import CloudState

    import time

    saved = CloudState().status() or {}
    held = (saved.get("awake") or {}).get("message")
    if held and not switch and time.time() - saved.get("written_at", 0) < 180:
        typer.echo(f"  The server says: {held}")


# ── Email accounts (memoreei.connectors.mail) ────────────────────────────────


def _mail_found() -> list:
    from memoreei.connectors.mail.apple_mail import MailUnavailable, found_accounts

    try:
        return found_accounts()
    except MailUnavailable as exc:
        typer.echo(f"  ✗ {exc}", err=True)
        raise typer.Exit(1) from None


def _mail_account(which: str):  # -> Account
    from memoreei.connectors.mail.accounts import find_account

    async def _run():
        async with _open_db() as db:
            return await find_account(db, which)

    account = asyncio.run(_run())
    if account is None:
        typer.echo(f"  ✗ No email account {which!r} here. `memoreei mail` lists them.", err=True)
        raise typer.Exit(1)
    return account


@mail_app.callback(invoke_without_command=True)
def mail_list(ctx: typer.Context) -> None:
    """The email accounts memoreei reads, and the ones Apple Mail has that it could."""
    if ctx.invoked_subcommand is not None:
        return
    import sys

    from memoreei.connectors.mail.accounts import list_accounts

    async def _run() -> list:
        async with _open_db() as db:
            return await list_accounts(db)

    added = asyncio.run(_run())
    by_location = {a.location: a for a in added}
    found = _mail_found() if sys.platform == "darwin" else []
    if not added and not found:
        typer.echo("No email accounts. Add a Gmail account with an App Password: "
                   "`memoreei mail add you@gmail.com --app-password`."
                   + (" Or add your accounts to Apple Mail, let it download, then "
                      "`memoreei mail add <address>`." if sys.platform == "darwin" else ""))
        return
    for a in added:
        state = f"last read {_fmt_time(a.last_synced_at)}" if a.last_synced_at else "not read yet"
        options = ", ".join(f for f, on in (("bulk mail", a.index_bulk), ("drafts", a.include_drafts)) if on)
        typer.echo(f"  ✓ {a.name:32} {a.address if a.label else '':28} {state}"
                   + (f"; includes {options}" if options else ""))
        if a.last_error:
            typer.echo(f"      ✗ {a.last_error}")
    for f in found:
        if f.location not in by_location:
            typer.echo(f"  · {f.address:32} {f.provider} in Apple Mail. "
                       f"`memoreei mail add {f.address}` to read it.")


def _messages(n: int) -> str:
    return f"{n} message" + ("" if n == 1 else "s")


@mail_app.command(name="add")
def mail_add(
    address: str = typer.Argument(..., help="The account's address, as `memoreei mail` lists it"),
    label: str = typer.Option(None, "--label", help="What to call it, like Work (default: the address)"),
    app_password: bool = typer.Option(
        False, "--app-password",
        help="Sign in to Gmail directly with an App Password (asked for, not echoed) instead of "
             "reading Apple Mail. The only way off a Mac."),
) -> None:
    """Read an email account: one Apple Mail has, or Gmail with an App Password. Its mail is
    stored at the next sync."""
    import sys

    from memoreei.connectors.mail.accounts import add_account

    if app_password or sys.platform != "darwin":
        _mail_add_imap(address, label)
        return
    matches = [f for f in _mail_found() if (f.address or "").lower() == address.strip().lower()]
    if not matches:
        typer.echo(f"  ✗ Apple Mail has no account {address!r} on this computer. "
                   "`memoreei mail` lists the ones it has.", err=True)
        raise typer.Exit(1)

    async def _run():
        async with _open_db() as db:
            return [await add_account(db, "apple_mail", f.address, f.location, label) for f in matches]

    added = asyncio.run(_run())
    typer.echo(f"  ✓ Reading {added[0].name} from Apple Mail. Its mail is stored at the next "
               "sync (`memoreei sync`, or the server's own round); a big mailbox takes a while.")


def _mail_add_imap(address: str, label: str | None) -> None:
    from memoreei.connectors.mail import add_imap_account
    from memoreei.connectors.mail.apple_mail import MailUnavailable
    from memoreei.connectors.mail.imap import APP_PASSWORDS_URL

    typer.echo(f"  Gmail needs an App Password, not your Google password. Make one at {APP_PASSWORDS_URL}")
    password = typer.prompt("  App Password", hide_input=True)

    async def _run():
        async with _open_db() as db:
            return await add_imap_account(db, address, password, label)

    try:
        account = asyncio.run(_run())
    except MailUnavailable as exc:
        typer.echo(f"  ✗ {exc}", err=True)
        raise typer.Exit(1)
    typer.echo(f"  ✓ Reading {account.name} from Gmail. Its mail is stored at the next sync "
               "(`memoreei sync`, or the server's own round); a big mailbox takes a while.")


@mail_app.command(name="remove")
def mail_remove(
    account: str = typer.Argument(..., help="Its address or label"),
    delete_mail: bool = typer.Option(False, "--delete-mail", help="Also delete the mail memoreei kept from it"),
    yes: bool = typer.Option(False, "--yes", help="Don't ask before deleting mail"),
) -> None:
    """Stop reading an account. Its mail stays searchable unless --delete-mail."""
    from memoreei.connectors.mail.accounts import remove_account

    found = _mail_account(account)
    if delete_mail and not yes:
        typer.confirm(f"Delete every message memoreei kept from {found.name}? "
                      "Paired memoreeis delete their copies too.", abort=True)

    async def _run() -> int:
        async with _open_db() as db:
            return await remove_account(db, found, delete_mail=delete_mail)

    deleted = asyncio.run(_run())
    typer.echo(f"  ✓ No longer reading {found.name}"
               + (f"; deleted its {_messages(deleted)}." if delete_mail else ". Its mail stays searchable."))


@mail_app.command(name="set")
def mail_set(
    account: str = typer.Argument(..., help="Its address or label"),
    label: str = typer.Option(None, "--label", help="A new name for it; '' for the address"),
    bulk: bool = typer.Option(None, "--bulk/--no-bulk", help="Store newsletters and other bulk mail"),
    drafts: bool = typer.Option(None, "--drafts/--no-drafts", help="Store drafts"),
    yes: bool = typer.Option(False, "--yes", help="Don't ask before deleting bulk mail"),
) -> None:
    """Change what's stored from an account. How mail ranks is each search's choice."""
    from memoreei.connectors.mail import change_account

    found = _mail_account(account)
    if bulk is False and found.index_bulk and not yes:
        typer.confirm(f"Delete the bulk mail already kept from {found.name}?", abort=True)

    async def _run() -> dict:
        async with _open_db() as db:
            return await change_account(db, found, label=label, index_bulk=bulk, include_drafts=drafts)

    changed = asyncio.run(_run())
    said = []
    if "label" in changed:
        said.append(f"called {changed['label'] or found.address}")
    if "index_bulk" in changed:
        deleted = changed["deleted"]
        said.append("bulk mail is stored from the next sync" if changed["index_bulk"] else
                    f"bulk mail is left out; deleted the {_messages(deleted)} kept before"
                    if deleted else "bulk mail is left out")
    if "include_drafts" in changed:
        said.append("drafts are " + ("stored from the next sync" if changed["include_drafts"]
                                     else "left out from now on"))
    typer.echo(f"  ✓ {found.name}: " + ("; ".join(said) if said else "nothing changed") + ".")


# ── Other memoreeis as sources (memoreei.peers) ──────────────────────────────


def _link_line(r: dict) -> str:
    if r["direction"] == "to":
        what = f"sends to {r['name']}"
        detail = f"{r['sent']} sent, last {_fmt_time(r['last_ok_at'])}"
        if r["excluded"]:
            detail += f", keeping back {', '.join(r['excluded'])}"
    else:
        what = f"receives from {r['name']}"
        detail = f"{r.get('held', 0)} held, last push {_fmt_time(r['last_ok_at'])}"
    state = "" if r["active"] else f"  (ended {_fmt_time(r['ended_at'])}: {r['ended_why']})"
    error = f"\n      last error: {r['last_error']}" if r["active"] and r.get("last_error") else ""
    return f"  {r['id'][-8:].lower():8}  {what:40}  {detail}{state}{error}"


@sources_app.command(name="list")
def sources_list() -> None:
    """Other memoreeis this one sends to, and those that send to it."""
    from memoreei.peers import store

    async def _run() -> list[dict]:
        async with _open_db() as db:
            held = await store.copies_by_link(db)
            return [{**r, "held": held.get(r["id"], 0)} for r in await store.links(db)]

    rows = asyncio.run(_run())
    if not rows:
        typer.echo("No other memoreeis. To add one: memoreei sources invite (on the one to send to),\n"
                   "then memoreei sources add-to <address> on the one with the messages.")
        return
    for r in rows:
        typer.echo(_link_line(r))


@sources_app.command(name="invite")
def sources_invite(
    wait: bool = typer.Option(True, "--wait/--no-wait", help="Wait here until the other memoreei has paired"),
) -> None:
    """Add another memoreei as a source: an address for it to send to, good for ten minutes."""
    import time as _time

    from memoreei.peers import store

    async def _make() -> tuple[str, str]:
        async with _open_db() as db:
            return await store.create_invite(db)

    token, code = asyncio.run(_make())
    typer.echo("On the memoreei with the messages, run (or paste the address into its dashboard,\n"
               "under Sources → Send to another memoreei):\n")
    for label, address in store.invite_addresses(token):
        typer.echo(f"  memoreei sources add-to {address}    ({label})")
    typer.echo(f"\nIt will show the code {typer.style(code, bold=True)}. Approve it there only if it matches.")
    if not wait:
        return

    async def _state() -> dict | None:
        async with _open_db() as db:
            return await store.invite(db, token)

    told = False
    deadline = _time.time() + store.INVITE_TTL
    while _time.time() < deadline:
        row = asyncio.run(_state())
        if row and row["link_id"]:
            typer.echo(f"\n  ✓ {row['claimed_by_name']} now sends its messages here.")
            return
        if row and row["claimed_by_name"] and not told:
            typer.echo(f"\n  {row['claimed_by_name']} asked; waiting for it to be approved there…")
            told = True
        _time.sleep(2)
    typer.echo("\nThe invitation expired. Run memoreei sources invite again.")
    raise typer.Exit(1)


@sources_app.command(name="add-to")
def sources_add_to(
    address: str = typer.Argument(..., help="The address from the other memoreei's invitation"),
    code: Optional[str] = typer.Option(None, help="The code it shows, to approve without being asked"),
) -> None:
    """Send this memoreei's messages to another one, from now on."""
    from memoreei.peers import client

    async def _claim() -> dict:
        async with _open_db() as db:
            return await client.claim(db, address)

    try:
        claimed = asyncio.run(_claim())
    except client.PairingError as e:
        typer.echo(f"  ✗ {e}")
        raise typer.Exit(1)
    typer.echo(f"\n  {claimed['name']} shows the code {typer.style(claimed['code'], bold=True)}.\n")
    if code is not None:
        if code.strip().upper() != claimed["code"]:
            typer.echo("  ✗ That isn't the code it shows. Nothing was sent.")
            raise typer.Exit(1)
    elif not typer.confirm(f"  Is it the same code there? Send every message here to {claimed['name']}?"):
        typer.echo("  Nothing was sent.")
        raise typer.Exit(1)

    async def _confirm() -> str:
        async with _open_db() as db:
            return await client.confirm(db, claimed)

    try:
        asyncio.run(_confirm())
    except client.PairingError as e:
        typer.echo(f"  ✗ {e}")
        raise typer.Exit(1)
    typer.echo(f"  ✓ This memoreei now sends its messages to {claimed['name']}, everything to start with.\n"
               "    While it runs, it sends whatever is new after each sync, and catches up after sleep.\n"
               "    To keep a source back: memoreei sources exclude ID signal (IDs in memoreei sources list).")


def _one_link(prefix: str):
    from memoreei.peers import store

    async def _run() -> list[dict]:
        async with _open_db() as db:
            return [r for r in await store.find_link(db, prefix) if r["active"]]

    found = asyncio.run(_run())
    if len(found) != 1:
        typer.echo(f"No single live pairing matches {prefix}. See: memoreei sources list")
        raise typer.Exit(1)
    return found[0]


@sources_app.command(name="end")
def sources_end(
    pairing: str = typer.Argument(..., help="Its ID or name from memoreei sources list"),
    keep: bool = typer.Option(False, "--keep", help="On the receiving side: keep the messages it sent"),
) -> None:
    """Stop sending to another memoreei, or stop taking what one sends (deleting what it sent, unless --keep)."""
    from memoreei.peers import client, store

    link = _one_link(pairing)

    async def _run() -> int:
        async with _open_db() as db:
            if link["direction"] == "to":
                await client.end(db, link, "ended here")
                return 0
            return await store.remove_source(db, link["id"], keep_messages=keep)

    deleted = asyncio.run(_run())
    if link["direction"] == "to":
        typer.echo(f"  ✓ No longer sending to {link['name']}. What it has stays there.")
    else:
        typer.echo(f"  ✓ No longer taking messages from {link['name']}"
                   + ("." if keep else f"; deleted the {deleted} it sent."))


def _set_excluded(pairing: str, items: list[str], exclude: bool) -> None:
    from memoreei.peers import push

    link = _one_link(pairing)
    if link["direction"] != "to":
        typer.echo("What goes is chosen on the memoreei that sends.")
        raise typer.Exit(1)
    now = set(link["excluded"])
    now = now | set(items) if exclude else now - set(items)

    async def _run() -> None:
        async with _open_db() as db:
            await push.set_excluded(db, link["id"], sorted(now))

    asyncio.run(_run())
    typer.echo(f"  ✓ Sending everything to {link['name']}" + (f" but {', '.join(sorted(now))}." if now else "."))


@sources_app.command(name="exclude")
def sources_exclude(
    pairing: str = typer.Argument(..., help="Its ID or name from memoreei sources list"),
    items: list[str] = typer.Argument(..., help="Platforms to keep back (signal, slack, …), or via:ID for "
                                                "what another memoreei sent here"),
) -> None:
    """Keep sources back from another memoreei. What it already has of them is deleted there."""
    _set_excluded(pairing, items, True)


@sources_app.command(name="include")
def sources_include(
    pairing: str = typer.Argument(..., help="Its ID or name from memoreei sources list"),
    items: list[str] = typer.Argument(..., help="Platforms to send again"),
) -> None:
    """Send sources again that were kept back, from the start."""
    _set_excluded(pairing, items, False)


@sources_app.command(name="push")
def sources_push() -> None:
    """Send what's waiting to the memoreeis this one sends to, now."""
    from memoreei.peers import push
    from memoreei.search.embeddings import get_provider

    async def _run() -> dict:
        async with _open_db() as db:
            return await push.push_all(db, get_provider(), force=True)

    out = asyncio.run(_run())
    if not out:
        typer.echo("This memoreei doesn't send to any other.")
    for link_id, r in out.items():
        typer.echo(f"  {link_id[-8:].lower()}: " + (f"✗ {r['error']}" if "error" in r else
                                                    f"✓ {r['sent']} sent, {r['deleted']} deletes"))


# ── The dashboard's password, 2FA and access from anywhere (memoreei.admin.account) ──


def _account_store_run(fn):  # type: ignore[no-untyped-def]
    """Run fn(AccountStore) against this home's database."""
    from memoreei.admin.account import AccountStore

    async def _run():  # type: ignore[no-untyped-def]
        async with _open_db() as db:
            return await fn(AccountStore(db))

    return asyncio.run(_run())


@admin_app.command(name="password")
def admin_password(
    from_stdin: bool = typer.Option(False, "--stdin", help="Read the new password from standard input, for scripts"),
) -> None:
    """Set or change the dashboard's password. Every browser signed in with the old one is signed out."""
    import sys

    from memoreei.admin import credentials

    if from_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = typer.prompt("New password", hide_input=True, confirmation_prompt="Again")
    from memoreei.admin import sso

    problem = credentials.password_problem(password) or (sso.environment_refusal() if sso.configured() else None)
    if problem:
        typer.echo(f"  ✗ {problem}", err=True)
        raise typer.Exit(1)
    hashed = credentials.hash_password(password)

    async def _set(store):  # type: ignore[no-untyped-def]
        from memoreei.admin import sso

        had = await store.has_password()
        await store.set_password(hashed)
        sso_was_on = sso.configured()
        if sso_was_on:
            await sso.turn_off(store)  # one or the other
        return had, (await store.account())["remote"], sso_was_on

    had, remote, sso_was_on = _account_store_run(_set)
    typer.echo(f"  ✓ Password {'changed: browsers signed in with the old one are signed out' if had else 'set'}.")
    if sso_was_on:
        typer.echo("  ✓ Sign-in by SSO is off: it's one or the other.")
    if not remote:
        typer.echo("The dashboard still answers only on this computer. To open it from anywhere too: "
                   "memoreei admin remote on")


@admin_app.command(name="reset")
def admin_reset(
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask first"),
) -> None:
    """Forgot the password, or lost your authenticator? Remove both, here on the computer."""
    if not yes:
        typer.confirm("Remove the dashboard's password and 2FA, and close it to everywhere but this computer?",
                      abort=True)

    async def _reset(store):  # type: ignore[no-untyped-def]
        await store.reset()

    _account_store_run(_reset)
    typer.echo("  ✓ No password, no 2FA: the dashboard answers only on this computer, to a one-time link "
               "(memoreei admin-url). Set a new password with: memoreei admin password")


@admin_app.command(name="remote")
def admin_remote(
    switch: str = typer.Argument(..., help="on or off"),
) -> None:
    """Let the dashboard answer away from this computer (on), or not (off). On needs a password."""
    if switch not in ("on", "off"):
        typer.echo("Say on or off.", err=True)
        raise typer.Exit(2)
    on = switch == "on"

    async def _switch(store):  # type: ignore[no-untyped-def]
        ok = await store.set_remote(on)
        if ok and not on:
            await store.end_sessions("password")
        return ok

    if not _account_store_run(_switch):
        typer.echo("Set a password first, with: memoreei admin password (or sign-in by SSO: memoreei admin sso set)",
                   err=True)
        raise typer.Exit(1)
    from memoreei.admin import sso

    typer.echo(f"  ✓ The dashboard answers away from this computer now, "
               f"{'by SSO' if sso.configured() else 'to the password'}." if on else
               "  ✓ The dashboard answers only on this computer again; browsers signed in from away are signed out.")


@admin_app.command(name="status")
def admin_status() -> None:
    """Whether the dashboard has a password and 2FA, and answers away from this computer."""
    async def _read(store):  # type: ignore[no-untyped-def]
        return await store.account(), await store.recovery_codes_left(), await store.sessions(), await store.signins(5)

    account, left, sessions, signins = _account_store_run(_read)
    from memoreei.admin import sso

    s = sso.settings(with_secret=True)
    if s.on:
        typer.echo(f"Sign-in: by SSO, with {s.label} ({s.issuer}), client {s.client_id}"
                   f"{'' if s.client_secret else ', no secret'}")
        typer.echo(f"Who may sign in: {', '.join(s.allow)}")
        typer.echo("From anywhere: " + ("on" if account["remote"] else "off (memoreei admin remote on)"))
        typer.echo(f"Signed in: {sum(x['how'] == 'sso' for x in sessions)} by SSO, "
                   f"{sum(x['how'] == 'link' for x in sessions)} by link")
        for x in signins:
            typer.echo(f"  {_fmt_time(x['at'])}  {'signed in' if x['ok'] else 'refused'}  from {x['peer'] or '?'}"
                       f"  ({'by SSO, ' + x['why'] if x['how'] == 'sso' else x['why']})")
        return
    if not account["password_hash"]:
        typer.echo("Password: none. The dashboard answers only on this computer (memoreei admin-url).")
        return
    typer.echo(f"Password: set {_fmt_time(account['password_set_at'])}")
    typer.echo(f"2FA: on since {_fmt_time(account['totp_set_at'])}, {left} recovery codes left"
               if account["totp_secret"] else "2FA: off (set it up on the dashboard's Security page)")
    typer.echo("From anywhere: " + ("on" if account["remote"] else "off (memoreei admin remote on)"))
    typer.echo(f"Signed in: {sum(s['how'] == 'password' for s in sessions)} by password, "
               f"{sum(s['how'] == 'link' for s in sessions)} by link")
    for s in signins:
        typer.echo(f"  {_fmt_time(s['at'])}  {'signed in' if s['ok'] else 'refused'}  from {s['peer'] or '?'}"
                   f"  ({s['why']})")


@sso_app.command(name="set")
def admin_sso_set(
    issuer: str = typer.Option(..., "--issuer", help="The provider's issuer, e.g. https://login.example.com"),
    client_id: str = typer.Option(..., "--client-id", help="The client ID the provider gave memoreei"),
    allow: str = typer.Option(..., "--allow", help="Who may sign in: emails (verified by the provider) or "
                                                   "subjects, comma-separated"),
    name: str = typer.Option("", "--name", help="What the sign-in button calls the provider"),
    secret_stdin: bool = typer.Option(False, "--secret-stdin", help="Read the client secret from standard input"),
    public: bool = typer.Option(False, "--public", help="No client secret: the provider registered a public client"),
    check: bool = typer.Option(True, "--check/--no-check", help="Fetch the provider's discovery document first"),
) -> None:
    """Sign in to the dashboard by SSO. The password and 2FA are removed: it's one or the other."""
    import sys

    from memoreei.admin import sso

    issuer = issuer.strip()  # exactly as the provider says it: a trailing / counts
    entries = tuple(a.strip() for a in allow.split(",") if a.strip())
    problem = sso.environment_refusal() or sso.issuer_problem(issuer) or sso.allow_problem(entries)
    if problem:
        typer.echo(f"  ✗ {problem}", err=True)
        raise typer.Exit(1)
    if secret_stdin:
        secret = sys.stdin.readline().strip()
    elif public:
        secret = ""
    else:
        secret = typer.prompt("Client secret", hide_input=True)
    if not secret and not public:
        typer.echo("  ✗ No client secret. For a public client (PKCE alone), say --public.", err=True)
        raise typer.Exit(1)
    if check:
        try:
            doc = asyncio.run(sso.discover(issuer, refresh=True))
        except sso.SSOError as e:
            typer.echo(f"  ✗ {e.reason}. (--no-check saves it anyway.)", err=True)
            raise typer.Exit(1)
        typer.echo(f"  ✓ {issuer} answers: signing in at {doc['authorization_endpoint']}")

    async def _on(store):  # type: ignore[no-untyped-def]
        had = await store.has_password()
        await sso.turn_on(store, issuer, client_id.strip(), entries, secret or None, name.strip() or None)
        return had, (await store.account())["remote"]

    had, remote = _account_store_run(_on)
    typer.echo("  ✓ Sign-in by SSO is on." + (" The password and 2FA are removed." if had else ""))
    from memoreei.admin.security import addresses

    origins = [a["url"].removesuffix("/admin/") for a in addresses()]
    from memoreei.cloud.state import CloudState

    device = CloudState().device()
    if device is not None:
        origins.insert(0, f"https://{device.hostname}")
    from memoreei.config import get_config

    cfg = get_config()
    if cfg.public_mcp_url:
        origins.insert(0, cfg.public_mcp_url.removesuffix("/mcp"))
    if origins:
        typer.echo("The provider must allow this redirect URI (one for each address you sign in at):")
        for o in dict.fromkeys(origins):
            typer.echo(f"  {o}{sso.CALLBACK}")
    else:
        typer.echo(f"The provider must allow <the dashboard's address>{sso.CALLBACK} as a redirect URI.")
    if not remote:
        typer.echo("The dashboard still answers only on this computer. To open it from anywhere too: "
                   "memoreei admin remote on")


@sso_app.command(name="off")
def admin_sso_off() -> None:
    """Turn sign-in by SSO off. Without a password the dashboard answers only on this computer."""
    from memoreei.admin import sso

    async def _off(store):  # type: ignore[no-untyped-def]
        await sso.turn_off(store)

    if why := sso.environment_refusal():
        typer.echo(f"  ✗ {why}", err=True)
        raise typer.Exit(1)
    _account_store_run(_off)
    typer.echo("  ✓ Sign-in by SSO is off; browsers signed in with it are signed out. "
               "Set a password with: memoreei admin password")


def _tell(title: str, text: str) -> None:
    """Say something to whoever opened Memoreei: a dialog when it came from the desktop
    launcher (there's no terminal to read), and stderr always."""
    import shutil
    import subprocess
    import sys

    typer.echo(f"memoreei: {title}. {text}", err=True)
    if not _has_display():
        return
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, f"Memoreei: {title}", 0x30)  # MB_ICONWARNING
        return
    from xml.sax.saxutils import escape

    for cmd in (
        ["zenity", "--warning", "--title", "Memoreei", *_zenity_icon(), "--no-wrap",
         "--text", f"<b>{escape(title)}</b>\n\n{escape(text)}"],
        ["kdialog", "--title", "Memoreei", "--sorry", f"{title}\n\n{text}"],
        ["notify-send", "-i", "cafe.caleb.Memoreei", title, text],
    ):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, capture_output=True)
            return


def _zenity_icon() -> list[str]:
    """The app's icon in a zenity dialog: --icon from zenity 4, --icon-name before it.
    A flag it doesn't know stops zenity showing anything, so ask which it is first."""
    import subprocess

    try:
        version = subprocess.run(["zenity", "--version"], capture_output=True, text=True, timeout=5).stdout
        major = int(version.strip().split(".")[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    return ["--icon=cafe.caleb.Memoreei" if major >= 4 else "--icon-name=cafe.caleb.Memoreei"]


def _log_says_why(tail: str) -> str:
    """The launcher's "couldn't start" dialog: where to look, and what's there already."""
    text = "The log says why. In a terminal: memoreei service logs"
    return f"{text}\n\nIts log ends:\n\n{tail.strip()}" if tail.strip() else text


def _tilde(path) -> str:
    import os

    home, path = os.path.expanduser("~"), str(path)
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _browser_env() -> dict[str, str]:
    """The environment for a browser we start: without what the bundle's own Python needs."""
    import os

    env = dict(os.environ)
    for name in ("MEMOREEI_BUNDLE", "FASTEMBED_CACHE_PATH", "HF_HUB_OFFLINE"):
        env.pop(name, None)
    return env


@app.command(name="open")
def open_dashboard(
    wait: int = typer.Option(60, "--wait", help="Seconds to wait for the server to start"),
) -> None:
    """Open the dashboard in a browser, starting Memoreei first if it isn't running.

    This is what the desktop launcher runs. The first time, it also sets Memoreei to
    start at login (the dashboard can switch that off).
    """
    import os
    import shutil
    import subprocess
    import sys
    import time

    from memoreei.config import config_env_path, ensure_home, get_config
    from memoreei.service import _port
    from memoreei.service import _systemd as sd

    port = get_config().port
    owner = _port.port_owner(port)  # always None off Linux: there, only is_memoreei() tells
    if owner is None and not sys.platform.startswith("linux"):
        if not _port.is_memoreei(port):
            _tell("Memoreei isn't running",
                  "Start Memoreei from the Start menu." if sys.platform == "win32"
                  else "Start Memoreei.app, or: memoreei service install")
            raise typer.Exit(1)
    elif owner is None:
        if not (sd.manager_available() and sd.unit_state()["installed"]):
            _tell(
                "Memoreei isn't running",
                "There's no Memoreei service here to start. Run: memoreei service install",
            )
            raise typer.Exit(1)
        # The first open turns on Start at Login; after that, the dashboard's switch decides.
        chosen = ensure_home() / ".start-at-login-chosen"
        result = sd.systemctl("start", sd.UNIT) if chosen.exists() else sd.start()
        chosen.touch()
        if result.returncode != 0:
            _tell("Memoreei couldn't start", _log_says_why(result.stderr.strip()))
            raise typer.Exit(1)
        if not sd.wait_until_listening(port, wait):
            _tell("Memoreei couldn't start", _log_says_why(sd.journal(8)))
            raise typer.Exit(1)
        owner = os.getuid()

    if owner is not None and owner != os.getuid():
        holder = _port.describe_holder(port)
        _tell(
            f"Port {port} is taken",
            f"{holder[:1].upper()}{holder[1:]} is using it. Give yours its own port by adding "
            f"this line, then open Memoreei again:\n\nMEMOREEI_PORT={port + 1}\n\n"
            f"to {_tilde(config_env_path())}",
        )
        raise typer.Exit(75)
    if not _port.is_memoreei(port):
        # Ours, but not (yet) answering as Memoreei: a server still starting, or another
        # of this user's programs.
        deadline = time.monotonic() + 15
        while not _port.is_memoreei(port):
            if time.monotonic() > deadline:
                _tell(f"Port {port} is taken", f"Memoreei's port is in use by {_port.describe_holder(port)}.")
                raise typer.Exit(75)
            time.sleep(0.5)

    link = _login_link()
    if sys.platform == "win32":
        os.startfile(link)  # the default browser, as the Start menu would open it
        return
    opener = shutil.which("xdg-open") or shutil.which("open")
    if not _has_display() or not opener:
        if not _has_display():
            typer.echo(_tunnel_hint(port), err=True)
        typer.echo(link)
        return
    subprocess.Popen(
        [opener, link], env=_browser_env(), start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


@app.command()
def setup(
    connector: Optional[str] = typer.Argument(
        None,
        help="Connector to configure (gmail, discord, telegram, slack, matrix, mastodon, signal, imessage, whatsapp, notes). Omit to choose interactively.",
    ),
    reset: bool = typer.Option(False, "--reset", help="Clear existing values before reconfiguring"),
) -> None:
    """Interactive setup — configure connectors and write them to config.env in the home directory."""
    import questionary
    from pathlib import Path
    from memoreei.config import config_env_path, current_settings, ensure_home, memoreei_home, save_settings

    ensure_home()
    env_path = config_env_path()
    env_lines = _read_env_lines(env_path)

    # First-time setup: no core settings written yet
    first_time = "EMBEDDING_PROVIDER" not in _parse_env_vars(env_lines)

    if first_time:
        typer.echo("\n  🗄️  Database setup\n")
        default_path = str(memoreei_home() / "memoreei.db")
        db_path = questionary.text(
            "  Where should Memoreei store its database?",
            default=default_path,
        ).ask()
        if db_path is None:
            raise typer.Exit(1)
        db_path = db_path.strip() or default_path
        # Ensure parent directory exists
        db_dir = Path(db_path).expanduser().parent
        db_dir.mkdir(parents=True, exist_ok=True)

        # The default follows the home directory, so only a custom path is written down.
        core_updates: list[tuple[str, str]] = []
        if Path(db_path).expanduser() != Path(default_path):
            core_updates.append(("MEMOREEI_DB_PATH", db_path))

        # Embedding provider
        typer.echo("\n  🔍  Embedding provider\n")
        typer.echo("  fastembed runs fully offline (recommended). openai requires an API key.")
        provider = questionary.select(
            "  Embedding provider:",
            choices=["fastembed", "openai"],
            default="fastembed",
        ).ask()
        if provider is None:
            raise typer.Exit(1)
        core_updates.append(("EMBEDDING_PROVIDER", provider))
        if provider == "openai":
            api_key = questionary.password("  OpenAI API key:").ask()
            if api_key is None:
                raise typer.Exit(1)
            if api_key.strip():
                core_updates.append(("OPENAI_API_KEY", api_key.strip()))

        # Background auto-sync
        typer.echo("\n  🔄  Background sync\n")
        typer.echo("  Keeps your sources up to date automatically while the server runs.")
        auto_sync = questionary.confirm(
            "  Enable background auto-sync?",
            default=True,
        ).ask()
        if auto_sync is None:
            raise typer.Exit(1)
        core_updates.append(("AUTO_SYNC", "true" if auto_sync else "false"))
        if auto_sync:
            interval_str = questionary.text(
                "  Sync interval (seconds):",
                default="300",
            ).ask()
            if interval_str is None:
                raise typer.Exit(1)
            core_updates.append(("AUTO_SYNC_INTERVAL", interval_str.strip() or "300"))

        save_settings(core_updates, env_lines)
        env_lines = _read_env_lines(env_path)  # reload after write
        typer.echo(f"\n  ✓ Database: {db_path}\n")

    if connector:
        # Single connector mode
        key = connector.lower().replace("-", "").replace("_", "")
        if key not in _CONNECTORS:
            typer.echo(f"Unknown connector: {connector}")
            typer.echo(f"Available: {', '.join(_CONNECTORS.keys())}")
            raise typer.Exit(1)
        selected_keys = [key]
    else:
        # Interactive multi-select with spacebar
        env_vars = current_settings()
        choices = [
            questionary.Choice(
                title=info["name"]
                + (" ✓" if _is_connector_configured(key, env_vars) else ""),
                value=key,
            )
            for key, info in _CONNECTORS.items()
        ]
        selected_keys = questionary.checkbox(
            "Select connectors to configure (space to toggle, enter to confirm):",
            choices=choices,
            instruction="",
        ).ask()
        if not selected_keys:
            typer.echo("\nNothing selected.")
            _offer_first_key()
            _offer_cloud()
            raise typer.Exit(0)

    # If --reset, remove existing vars for selected connectors from env_lines
    if reset:
        vars_to_clear = set()
        for key in selected_keys:
            for var_name, *_ in _CONNECTORS[key]["vars"]:
                vars_to_clear.add(var_name)
        env_lines = [
            line for line in env_lines
            if not any(
                line.strip().startswith(f"{v}=") or line.strip().startswith(f"{v} =")
                for v in vars_to_clear
            )
        ]

    # Prompt for each selected connector
    all_updates: list[tuple[str, str]] = []
    configured: list[str] = []

    for key in selected_keys:
        updates = _prompt_connector_vars(key)
        if updates:
            all_updates.extend(updates)
            configured.append(key)

    if not all_updates:
        typer.echo("\n  Nothing to save.")
        _offer_first_key()
        _offer_cloud()
        raise typer.Exit(0)

    if reset:
        # Cleared secrets are in the database, not in env_lines: clear them there too.
        from memoreei.storage.vault import SECRET_VARS
        entered = {name for name, _ in all_updates}
        all_updates = [(v, "") for v in sorted((vars_to_clear & SECRET_VARS) - entered)] + all_updates
    save_settings(all_updates, env_lines)

    typer.echo(f"\n  ✓ Saved: settings to {env_path}, tokens into the encrypted database\n")
    for key in configured:
        sync_name = _CONNECTORS[key].get("sync_name", key)
        typer.echo(f"  Test: memoreei sync {sync_name}")
    typer.echo(f"\n  Check all: memoreei config\n")
    _offer_first_key()
    _offer_cloud()


def _offer_first_key() -> None:
    """At the end of setup, offer to create the network server's first API key."""
    import questionary

    async def _count() -> int:
        async with _open_db() as db:
            return len(await db.list_api_keys())

    if asyncio.run(_count()):
        return
    typer.echo("  🔑  Network access\n")
    typer.echo("  Other machines reach this server with an API key, one per client.")
    create = questionary.confirm("  Create the first key now?", default=True).ask()
    if not create:
        typer.echo("\n  Later: memoreei key create <name>\n")
        return
    name = questionary.text("  Name it after the client that will use it:", default="laptop").ask()
    if not name or not name.strip():
        typer.echo("\n  Later: memoreei key create <name>\n")
        return
    _create_key(name.strip())


def _offer_cloud() -> None:
    """At the end of setup, say how to reach memoreei from Claude.ai or ChatGPT. Says only."""
    from memoreei.admin.cloud import offer_visible
    from memoreei.admin.connections import SELF_HOST_URL

    if not offer_visible():
        return
    typer.echo("  ☁  Claude.ai and ChatGPT\n")
    typer.echo("  To use memoreei from them, with nothing to open on your router: memoreei cloud connect")
    typer.echo(f"  (Or your own tunnel: {SELF_HOST_URL})\n")


@app.command()
def config() -> None:
    """Show current configuration and connector readiness."""
    from memoreei.config import get_config

    cfg = get_config()

    def _show(label: str, value: object, *, mask: bool = False) -> None:
        if value:
            display = "***" if mask else str(value)
            typer.echo(f"  {label:30s} {display}")
        else:
            typer.echo(typer.style(f"  {label:30s} (not set)", fg=typer.colors.YELLOW))

    from memoreei.config import config_env_path, memoreei_home

    typer.echo("=== Core ===")
    _show("MEMOREEI_HOME", str(memoreei_home()))
    _show("Config file", str(config_env_path()) + ("" if config_env_path().exists() else " (missing)"))
    _show("MEMOREEI_DB_PATH", cfg.db_path)
    from memoreei.storage.key import key_source
    _show("Database key", key_source(cfg.db_path))
    _show("EMBEDDING_PROVIDER", cfg.embedding_provider)
    _show("AUTO_SYNC", cfg.auto_sync)
    _show("SYNC_INTERVAL", cfg.sync_interval)

    typer.echo("\n=== Network server ===")
    _show("MEMOREEI_HOST", cfg.host)
    _show("MEMOREEI_PORT", cfg.port)
    _show("MEMOREEI_PUBLIC_URL", cfg.public_url)
    _show("MEMOREEI_TLS_CERT", cfg.tls_cert)
    _show("MEMOREEI_TLS_KEY", cfg.tls_key)

    typer.echo("\n=== Discord ===")
    _show("DISCORD_BOT_TOKEN", cfg.discord_token, mask=True)
    _show("DISCORD_CHANNEL_ID", cfg.discord_channel_id)

    typer.echo("\n=== Telegram ===")
    _show("TELEGRAM_BOT_TOKEN", cfg.telegram_token, mask=True)
    _show("TELEGRAM_CHAT_ID", cfg.telegram_chat_id)

    typer.echo("\n=== Matrix ===")
    _show("MATRIX_HOMESERVER", cfg.matrix_homeserver)
    _show("MATRIX_ACCESS_TOKEN", cfg.matrix_access_token, mask=True)
    _show("MATRIX_ROOM_ID", cfg.matrix_room_id)

    typer.echo("\n=== Slack ===")
    _show("SLACK_BOT_TOKEN", cfg.slack_bot_token, mask=True)
    _show("SLACK_CHANNEL_ID", cfg.slack_channel_id)

    typer.echo("\n=== Gmail ===")
    _show("GMAIL_EMAIL", cfg.gmail_email)
    _show("GMAIL_APP_PASSWORD", cfg.gmail_app_password, mask=True)

    typer.echo("\n=== Mastodon ===")
    _show("MASTODON_INSTANCE", cfg.mastodon_instance)
    _show("MASTODON_HASHTAG", cfg.mastodon_hashtag)
    _show("MASTODON_ACCESS_TOKEN", cfg.mastodon_access_token, mask=True)

    typer.echo("\n=== Ready connectors ===")
    connectors = cfg.configured_connectors()
    if connectors:
        for c in connectors:
            typer.echo(typer.style(f"  ✓ {c}", fg=typer.colors.GREEN))
    else:
        typer.echo("  (none configured)")


# -- Attachments ----------------------------------------------------------------------

attachments_app = typer.Typer(
    help="Photos, videos and files that came with messages: kept, and their words made searchable",
    invoke_without_command=True)
app.add_typer(attachments_app, name="attachments")


def _attachment_platform(source: str) -> str | None:
    from memoreei.attachments import PLATFORMS

    source = source.strip().lower()
    if source == "all":
        return None
    if source in ("mail", "gmail"):
        source = "email"
    if source not in PLATFORMS:
        typer.echo(f"  ✗ {source!r} isn't a source attachments are kept from. One of: "
                   f"{', '.join(PLATFORMS)}, or all.", err=True)
        raise typer.Exit(1)
    return source


@attachments_app.callback()
def attachments_status(ctx: typer.Context) -> None:
    """Which sources attachments are kept from, and how far reading them has got."""
    if ctx.invoked_subcommand is not None:
        return
    from memoreei.attachments.status import size_words, summary

    async def _run() -> dict:
        async with _open_db() as db:
            return await summary(db)

    s = asyncio.run(_run())
    for row in s["sources"]:
        mark = typer.style("on ", fg=typer.colors.GREEN) if row["on"] else "off"
        line = f"  {mark}  {row['name']:<9}"
        if row["done"] or row["waiting"] or row["kept"]:
            line += (f"  {row['done']} read, {row['waiting']} waiting, {row['skipped']} with nothing to read; "
                     f"{row['kept']} kept ({size_words(row['bytes'])})")
        typer.echo(line)
    readers = s["readers"]
    typer.echo(f"\n  Photos:     {readers['photos'] or 'no OCR on this computer (install tesseract)'}")
    typer.echo(f"  Recordings: {readers['sound'] or 'faster-whisper is not installed'}")
    typer.echo(f"  Copies are kept up to {s['max']} a file (MEMOREEI_ATTACHMENTS_MAX_MB).")
    if not any(r["on"] for r in s["sources"]):
        typer.echo("\n  Turn them on with `memoreei attachments on <source>` or `… on all`.")


@attachments_app.command(name="on")
def attachments_on(source: str = typer.Argument("all", help="imessage, whatsapp, signal, email, or all")) -> None:
    """Keep a source's attachments, its history too, and read the words in them."""
    from memoreei.attachments import set_enabled

    platform = _attachment_platform(source)

    async def _run() -> None:
        async with _open_db() as db:
            await set_enabled(db, platform, True)

    asyncio.run(_run())
    typer.echo(f"  ✓ Keeping attachments from {source}. They're read after the next sync, in the "
               "background (`memoreei attachments read` reads them now).")


@attachments_app.command(name="off")
def attachments_off(source: str = typer.Argument("all", help="imessage, whatsapp, signal, email, or all")) -> None:
    """Stop keeping a source's attachments. What was kept stays."""
    from memoreei.attachments import set_enabled

    platform = _attachment_platform(source)

    async def _run() -> None:
        async with _open_db() as db:
            await set_enabled(db, platform, False)

    asyncio.run(_run())
    typer.echo(f"  ✓ No longer keeping attachments from {source}. What was kept stays searchable.")


@attachments_app.command(name="read")
def attachments_read(limit: int = typer.Option(None, "--limit", "-n", help="Stop after this many")) -> None:
    """Look through the sources for attachments and read them now, here."""
    from memoreei.attachments import enabled_platforms
    from memoreei.attachments.sources import scan
    from memoreei.attachments.worker import run

    if not enabled_platforms():
        typer.echo("  Attachments are off everywhere. `memoreei attachments on all` turns them on.")
        return

    async def _run() -> dict:
        async with _open_tools() as tools:
            queued = await scan(tools.db)
            new = sum(v for v in queued.values() if isinstance(v, int))
            if new:
                typer.echo(f"  Found {new} new attachment(s). Reading (Ctrl-C stops; it carries on next time)...")
            return await run(tools.db, tools.embedder, limit=limit)

    counts = asyncio.run(_run())
    typer.echo(f"  ✓ {counts.get('done', 0)} read, {counts.get('skipped', 0)} with nothing to read, "
               f"{counts.get('failed', 0)} to try again later.")


@attachments_app.command(name="retry")
def attachments_retry() -> None:
    """Try every attachment that couldn't be read again: after installing OCR, say."""
    from memoreei.attachments.store import retry_failed

    async def _run() -> int:
        async with _open_db() as db:
            return await retry_failed(db)

    typer.echo(f"  ✓ {asyncio.run(_run())} attachment(s) will be tried again at the next sync.")


@attachments_app.command(name="save")
def attachments_save(
    attachment_id: str = typer.Argument(..., help="The attachment's id, as search results show it"),
    path: Path = typer.Argument(..., help="Where to write it: a file, or a folder to put it in"),
) -> None:
    """Write a kept attachment back out to a file."""
    from memoreei.attachments.store import get, read_data

    async def _run() -> tuple:
        async with _open_db() as db:
            return await get(db, attachment_id), await read_data(db, attachment_id)

    att, data = asyncio.run(_run())
    if att is None:
        typer.echo("  ✗ No attachment with that id.", err=True)
        raise typer.Exit(1)
    if data is None:
        typer.echo(f"  ✗ No copy of it was kept ({att.note or 'bigger than the size limit, or not read yet'}).",
                   err=True)
        raise typer.Exit(1)
    target = path / (Path(att.name or "attachment").name) if path.is_dir() else path
    target.write_bytes(data)
    typer.echo(f"  ✓ Wrote {target}")
