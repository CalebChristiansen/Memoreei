from __future__ import annotations

import asyncio
import sys
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from memoreei.service._macos_access import ACCESS_OK

if TYPE_CHECKING:
    from memoreei.config import Config
    from memoreei.tools.memory_tools import MemoryTools


class SyncManager:
    """On-demand sync manager with optional background polling."""

    def __init__(self) -> None:
        self._lock: asyncio.Lock | None = None
        self._everything_lock: asyncio.Lock | None = None
        self._last_sync: dict[str, float] = {}
        # The last sync_everything: {"finished_at": epoch seconds, "result": …}, for status.
        self.last_run: dict[str, Any] | None = None
        # Whether the last iMessage sync could read chat.db; None until one has run.
        self._imessage_ok: bool | None = None
        # Asked for while a sync ran (an email account added): run once more after it.
        self.again = False

    @property
    def running(self) -> bool:
        return self._everything_lock is not None and self._everything_lock.locked()

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def last_sync_time(self, source: str = "_all") -> float:
        return self._last_sync.get(source, 0.0)

    async def _run_discord_sync(self, tools: MemoryTools) -> int:
        import os
        if not os.environ.get("DISCORD_BOT_TOKEN"):
            return 0
        try:
            result = await tools.sync_discord_tool()
            count = result.get("synced", 0)
            if count > 0:
                print(f"[sync_manager] Synced {count} new Discord messages", file=sys.stderr)
            return count
        except Exception as e:
            print(f"[sync_manager] Discord sync error: {e}", file=sys.stderr)
            return 0

    async def sync_source(self, source_name: str, tools: MemoryTools) -> int:
        """Sync a specific connector by name. Returns new message count. Raises on error."""
        lock = self._get_lock()
        async with lock:
            count = 0
            if source_name == "discord":
                count = await self._run_discord_sync(tools)
            elif source_name == "telegram":
                try:
                    result = await tools.sync_telegram_tool()
                    count = result.get("synced", 0)
                except Exception as e:
                    print(f"[sync_manager] Telegram sync error: {e}", file=sys.stderr)
            elif source_name == "matrix":
                try:
                    result = await tools.sync_matrix_tool()
                    count = result.get("synced", 0)
                except Exception as e:
                    print(f"[sync_manager] Matrix sync error: {e}", file=sys.stderr)
            elif source_name == "slack":
                try:
                    result = await tools.sync_slack_tool()
                    count = result.get("synced", 0)
                except Exception as e:
                    print(f"[sync_manager] Slack sync error: {e}", file=sys.stderr)
            elif source_name == "email":
                try:
                    result = await tools.sync_email_tool()
                    count = result.get("synced", 0)
                except Exception as e:
                    print(f"[sync_manager] Email sync error: {e}", file=sys.stderr)
            elif source_name == "mastodon":
                try:
                    result = await tools.sync_mastodon_tool()
                    count = result.get("synced", 0)
                except Exception as e:
                    print(f"[sync_manager] Mastodon sync error: {e}", file=sys.stderr)
            elif source_name == "imessage":
                try:
                    result = await tools.sync_imessage_tool()
                    count = result.get("synced", 0)
                    if "error" in result:
                        self._imessage_ok = False
                        print(f"[sync_manager] iMessage sync error: {result['error']}", file=sys.stderr)
                    elif not self._imessage_ok:
                        # The startup check runs once, so a grant made after it would
                        # otherwise leave "missing" as the log's last word on access.
                        self._imessage_ok = True
                        print(f"{ACCESS_OK} (the iMessage sync read the Messages database)", file=sys.stderr)
                except Exception as e:
                    self._imessage_ok = False
                    print(f"[sync_manager] iMessage sync error: {e}", file=sys.stderr)
            elif source_name == "whatsapp":
                result = await tools.sync_whatsapp_tool()
                if "error" in result:
                    # Raised, so the dashboard shows it as a problem with this source
                    # rather than as a quiet zero.
                    print(f"[sync_manager] WhatsApp sync error: {result['error']}", file=sys.stderr)
                    raise RuntimeError(result["error"])
                count = result.get("synced", 0)
            elif source_name == "notes":
                result = await tools.sync_notes_tool()
                if "error" in result:
                    print(f"[sync_manager] Apple Notes sync error: {result['error']}", file=sys.stderr)
                    raise RuntimeError(result["error"])
                count = result.get("synced", 0)
                if result.get("updated") or result.get("marked") or result.get("removed"):
                    print(f"[sync_manager] Apple Notes: {result.get('updated', 0)} edited, "
                          f"{result.get('marked', 0)} parts marked deleted, "
                          f"{result.get('removed', 0)} removed (mirrored)", file=sys.stderr)
            elif source_name == "mail":
                result = await tools.sync_mail_tool()
                if "error" in result:
                    # Raised, so the dashboard shows the trouble; the other accounts'
                    # mail was still stored. Counts only in the log, never addresses.
                    print(f"[sync_manager] Mail: {result.get('synced', 0)} new; an account "
                          "could not be read", file=sys.stderr)
                    raise RuntimeError(result["error"])
                count = result.get("synced", 0)
            elif source_name == "signal":
                result = await tools.sync_signal_tool()
                if "error" in result:
                    print(f"[sync_manager] Signal sync error: {result['error']}", file=sys.stderr)
                    raise RuntimeError(result["error"])
                count = result.get("synced", 0)
                if result.get("updated") or result.get("marked") or result.get("removed"):
                    # Counts only: which messages changed is nobody's business but theirs.
                    print(f"[sync_manager] Signal: {result.get('updated', 0)} updated, "
                          f"{result.get('marked', 0)} marked gone from Signal, "
                          f"{result.get('removed', 0)} removed (mirrored)", file=sys.stderr)
            else:
                print(f"[sync_manager] Unknown source: {source_name}", file=sys.stderr)
                return 0
            self._last_sync[source_name] = time.monotonic()
            return count

    @staticmethod
    async def _sources(tools: MemoryTools, cfg: Config) -> list[str]:
        """Every connector to run: those configured in config.env, and mail when an
        email account has been added (they live in the database, not config.env)."""
        sources = list(cfg.configured_connectors())
        if await tools.has_mail_accounts():
            sources.append("mail")
        return sources

    async def refresh_all(self, tools: MemoryTools) -> int:
        """Sync all configured sources. Returns total new message count."""
        from memoreei.config import get_config
        cfg = get_config()
        total = 0
        for source in await self._sources(tools, cfg):
            total += await self.sync_source(source, tools)
        self._last_sync["_all"] = time.monotonic()
        return total

    async def sync_everything(self, tools: MemoryTools) -> dict[str, Any]:
        """Run every configured connector, then re-read changed registered imports.

        This is what the argument-free `sync` tool and `memoreei sync` do. It only
        refreshes sources configured on this machine; it never takes a path or a token.
        """
        from memoreei.config import get_config
        from memoreei.imports import resync_imports

        if self._everything_lock is None:
            self._everything_lock = asyncio.Lock()
        async with self._everything_lock:
            while True:
                self.again = False
                connectors: dict[str, Any] = {}
                for source in await self._sources(tools, get_config()):
                    try:
                        connectors[source] = await self.sync_source(source, tools)
                    except Exception as e:
                        connectors[source] = {"error": str(e)}
                imports = await resync_imports(tools)
                attachments = await self._attachments(tools)
                self._last_sync["_all"] = time.monotonic()
                total = sum(v for v in connectors.values() if isinstance(v, int))
                total += sum(i.get("new", 0) for i in imports)
                result = {"connectors": connectors, "imports": imports, "new_messages": total}
                if attachments:
                    result["attachments_queued"] = attachments
                self.last_run = {"finished_at": time.time(), "result": result}
                from memoreei.peers.push import pusher

                pusher.kick()  # whatever is new goes on to paired memoreeis
                if not self.again:
                    break
        return result

    @staticmethod
    async def _attachments(tools: MemoryTools) -> dict[str, Any]:
        """Queue the attachments of the sources they're on for (memoreei.attachments), and
        start reading them in the background. Mail queued its own as it was read."""
        from memoreei.attachments import enabled_platforms
        from memoreei.attachments.sources import scan
        from memoreei.attachments.worker import worker

        if not enabled_platforms():
            return {}
        queued = await scan(tools.db)
        try:
            worker.kick(tools)
        except RuntimeError:  # no running loop to read in: `memoreei attachments read` does it
            pass
        return {k: v for k, v in queued.items() if v}

    async def auto_sync_loop(
        self, get_tools: Callable[[], Awaitable[MemoryTools]], get_cfg: Callable[[], Config]
    ) -> None:
        """Background sync, for as long as the server runs.

        Settings are read afresh each round, so turning AUTO_SYNC on or changing the
        interval in config.env (the dashboard does both) needs no restart.
        """
        print("[sync_manager] Background sync loop started", file=sys.stderr)
        while True:
            try:
                await asyncio.sleep(get_cfg().sync_interval)
            except asyncio.CancelledError:
                print("[sync_manager] Background loop cancelled", file=sys.stderr)
                raise
            if not get_cfg().auto_sync:
                continue
            try:
                await self.sync_everything(await get_tools())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[sync_manager] Background sync error: {e}", file=sys.stderr)
