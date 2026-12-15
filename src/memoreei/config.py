from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

DEFAULT_PORT = 3679  # "DORY" on a phone keypad
DEFAULT_HOST = "0.0.0.0"

# Set by the CLI's --home option; beats MEMOREEI_HOME and the default.
_home_override: str | None = None
_env_loaded = False
# Variables set in the real environment before any file was read; a reload never
# overrides them, so they keep winning over config.env as they did at startup.
_process_env_keys: frozenset[str] = frozenset()


def set_home(path: str | None) -> None:
    """Point memoreei at a different home directory (the CLI's --home)."""
    global _home_override, _config, _env_loaded
    _home_override = path
    _config = None
    _env_loaded = False


def default_home(platform: str | None = None) -> str:
    """Where memoreei keeps its data when nothing says otherwise.

    macOS follows the Mac convention (and is where Memoreei.app looks), so the app and
    the pip-installed CLI share one set of keys and one database. Linux follows XDG,
    which is where the packages' user unit looks. Windows keeps it in Local AppData, which
    doesn't roam (a database that size shouldn't follow a domain login around), and is
    where the Windows app looks. Elsewhere, a dot directory in the home folder.
    """
    platform = platform or sys.platform
    if platform == "darwin":
        return "~/Library/Application Support/Memoreei"
    if platform == "win32":
        return str(Path(_local_appdata()) / "Memoreei")
    if platform.startswith("linux"):
        # The spec says a relative XDG_DATA_HOME is invalid and to be ignored.
        xdg = os.environ.get("XDG_DATA_HOME", "")
        return f"{xdg}/memoreei" if xdg.startswith("/") else "~/.local/share/memoreei"
    return "~/.memoreei"


def _local_appdata() -> str:
    """%LOCALAPPDATA%, or where Windows puts it when the variable is missing."""
    return os.environ.get("LOCALAPPDATA") or str(Path("~/AppData/Local").expanduser())


def legacy_home() -> Path | None:
    """``~/.memoreei`` on Linux (data from before 0.4) or Windows (from before the Windows
    app), if it holds data and isn't in use.

    Nothing moves it: the dashboard says where it is, and the person decides.
    """
    if not (sys.platform.startswith("linux") or sys.platform == "win32"):
        return None
    old = Path("~/.memoreei").expanduser()
    if old.resolve() == memoreei_home().resolve():
        return None
    if (old / "memoreei.db").is_file() or (old / "config.env").is_file():
        return old
    return None


def model_cache_dir(platform: str | None = None) -> Path:
    """Where the fastembed model is downloaded to: a per-user cache.

    fastembed's own default is /tmp/fastembed_cache, which one user's download makes
    unwritable for every other user on the machine, and a reboot empties. The
    ``FASTEMBED_CACHE_PATH`` variable (which Memoreei.app and the Linux packages set)
    still wins.
    """
    if custom := os.environ.get("FASTEMBED_CACHE_PATH"):
        return Path(custom).expanduser()
    if (platform or sys.platform) == "darwin":
        return Path("~/Library/Caches/Memoreei/models").expanduser()
    if (platform or sys.platform) == "win32":
        return Path(_local_appdata()) / "Memoreei" / "Cache" / "models"
    xdg = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(xdg).expanduser() / "memoreei" / "models"


def memoreei_home() -> Path:
    """The directory holding config.env and memoreei.db.

    ``--home`` › ``MEMOREEI_HOME`` › default_home(). Not created here; see ensure_home().
    """
    raw = _home_override or os.environ.get("MEMOREEI_HOME") or default_home()
    return Path(raw).expanduser()


def ensure_home() -> Path:
    """Create the home directory (mode 700) if it doesn't exist, and return it."""
    home = memoreei_home()
    if not home.exists():
        home.mkdir(parents=True, mode=0o700)
    return home


def config_env_path() -> Path:
    return memoreei_home() / "config.env"


def live_setting(name: str) -> str:
    """A setting as it is now: from the real environment if it was set there when this
    process started, else from config.env as the file stands. For settings a running
    server should follow without a restart (stay-awake, mirroring deletions)."""
    if name in _process_env_keys:
        return os.environ.get(name, "")
    path = config_env_path()
    if not path.is_file():
        return ""
    from dotenv import dotenv_values

    return dotenv_values(path).get(name) or ""


def serving_path() -> Path:
    return memoreei_home() / "serving.json"


def record_serving(host: str, port: int, tls: bool) -> None:
    """Say where this server really listens, for the CLI's links and invitations to read.

    ``serve --port`` can differ from MEMOREEI_PORT; another process can't know that
    otherwise. Removed when the server stops; a stale one is ignored by its pid.
    """
    import atexit
    import json

    path = serving_path()
    try:
        path.write_text(json.dumps({"pid": os.getpid(), "host": host, "port": port, "tls": tls}))
    except OSError:
        return
    pid = os.getpid()

    def _remove() -> None:
        try:
            if json.loads(path.read_text()).get("pid") == pid:
                path.unlink()
        except (OSError, ValueError):
            pass

    atexit.register(_remove)


def pid_alive(pid: int) -> bool:
    """Whether process *pid* exists. Never signals it: on Windows ``os.kill(pid, 0)``
    isn't a check but CTRL_C_EVENT, which would stop a console server."""
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: alive, someone else's
        try:
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True  # alive, someone else's
    except OSError:
        return False
    return True


def stop_self() -> None:
    """Ask this process to shut down as SIGTERM would, from any thread. On Windows
    ``os.kill(os.getpid(), SIGTERM)`` is TerminateProcess, with no shutdown at all;
    raising the signal runs uvicorn's handler instead."""
    import signal

    if sys.platform == "win32":
        signal.raise_signal(signal.SIGTERM)
    else:
        os.kill(os.getpid(), signal.SIGTERM)


def listening() -> tuple[str, int, bool]:
    """(host, port, tls) of the server running from this home, or the configured ones.

    From serving.json while the process that wrote it is alive, so a server started with
    ``--port`` gets links and invitations that lead to it.
    """
    import json

    cfg = get_config()
    configured = (cfg.host, cfg.port, bool(cfg.tls_cert))
    try:
        rec = json.loads(serving_path().read_text())
        pid, port = int(rec["pid"]), int(rec["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return configured
    if not pid_alive(pid):
        return configured
    return str(rec.get("host") or cfg.host), port, bool(rec.get("tls"))


def load_env() -> None:
    """Load settings into os.environ, once.

    Real environment variables win, then a ``.env`` in the current directory (for
    development), then ``$MEMOREEI_HOME/config.env``. The cwd ``.env`` is read first so it
    may itself set MEMOREEI_HOME.

    The Linux packages (MEMOREEI_BUNDLE) skip the cwd ``.env``: their service runs in the
    home folder, where a ``.env`` is more likely some other project's than memoreei's.
    """
    global _env_loaded, _process_env_keys
    if _env_loaded:
        return
    _env_loaded = True
    _process_env_keys = frozenset(os.environ)
    cwd_env = Path(".env")
    if not os.environ.get("MEMOREEI_BUNDLE") and cwd_env.is_file():
        load_dotenv(cwd_env)
    home_env = config_env_path()
    if home_env.is_file():
        load_dotenv(home_env)
    _load_secrets(replace=False)


def reload_config() -> None:
    """Re-read config.env after it has been edited, for a server that's already running.

    Values from config.env replace what was loaded from it before, and so do the
    database's secrets; variables from the real environment still win, as they did at
    startup.
    """
    global _config
    path = config_env_path()
    if path.is_file():
        for key, value in dotenv_values(path).items():
            if key not in _process_env_keys:
                os.environ[key] = value or ""
    _load_secrets(replace=True)
    _config = None


# Secrets this process took from the database, so a reload can drop one that's gone.
_from_vault: set[str] = set()


def _db_path() -> str:
    return os.path.expanduser(os.environ.get("MEMOREEI_DB_PATH") or str(memoreei_home() / "memoreei.db"))


def _load_secrets(*, replace: bool) -> None:
    """Move any secrets out of config.env into the database, then into os.environ.

    The real environment always wins; anything else already set (a development
    ``.env``) wins at startup, and the database wins on a reload, as config.env does.
    """
    from memoreei.storage import vault

    db_path = _db_path()
    if moved := vault.move_out_of_env(db_path, config_env_path()):
        print(f"[config] Moved {', '.join(moved)} from config.env into the database", file=sys.stderr)
    stored = vault.read_secrets(db_path)
    for name in _from_vault - stored.keys():
        if name not in _process_env_keys:
            os.environ.pop(name, None)
    _from_vault.clear()
    for name, value in stored.items():
        if name.startswith(vault.UNSHARED_PREFIXES):
            continue  # read by their own connector, never handed to child processes
        if name in _process_env_keys or (not replace and name in os.environ):
            continue
        os.environ[name] = value
        _from_vault.add(name)


def current_settings() -> dict[str, str]:
    """What's set up: config.env's settings and the database's secrets, as the dashboard
    and `memoreei setup` show them."""
    from memoreei.catalog import parse_env_vars, read_env_lines
    from memoreei.storage import vault

    load_env()
    values = parse_env_vars(read_env_lines(config_env_path()))
    values.update({k: v for k, v in vault.read_secrets(_db_path()).items()
                   if not k.startswith(vault.UNSHARED_PREFIXES)})
    return values


def save_settings(updates: list[tuple[str, str]], env_lines: list[str] | None = None) -> None:
    """Save settings where each belongs, then reload: secrets into the database, the rest
    into config.env. An empty value clears one. *env_lines* replaces config.env's current
    lines as the base the updates are applied to (setup's --reset)."""
    from memoreei.catalog import read_env_lines, write_env_updates
    from memoreei.storage import vault

    load_env()
    path = config_env_path()
    plain = [(k, v) for k, v in updates if k not in vault.SECRET_VARS]
    secret = {k: v for k, v in updates if k in vault.SECRET_VARS}
    if plain or env_lines is not None:
        ensure_home()
        write_env_updates(path, read_env_lines(path) if env_lines is None else env_lines, plain)
    if secret:
        reload_config()  # a MEMOREEI_DB_PATH just written says where they go
        vault.write_secrets(_db_path(), secret)
    reload_config()


@dataclass
class Config:
    # Core
    db_path: str = ""
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    public_url: str | None = None
    tls_cert: str | None = None
    tls_key: str | None = None
    embedding_provider: str = "fastembed"
    openai_api_key: str | None = None
    auto_sync: bool = False
    sync_interval: int = 300

    # The public listener (memoreei.public): /mcp for the internet, behind memoreei's own
    # sign-in (memoreei.oauth) and mem_ keys. Off unless a port is set or Memoreei Cloud
    # is connected. Sign-in needs the public address, public_mcp_url, to be its issuer.
    public_port: int | None = None
    public_host: str = "127.0.0.1"
    public_mcp_url: str | None = None
    public_tls_cert: str | None = None
    public_tls_key: str | None = None
    trusted_proxy: str | None = None

    # Memoreei Cloud (memoreei.cloud): where to enroll, and whether to offer it.
    cloud_url: str = "https://auth.memoreei.com"
    cloud_tunnel_url: str | None = None
    cloud_offer: bool = True
    # Whether the Cloud page suggests a password, for the dashboard from anywhere.
    password_offer: bool = True
    # Sign-in by SSO isn't here: a running server follows MEMOREEI_SSO_* as they change
    # (memoreei.admin.sso.settings).

    # Discord
    discord_token: str | None = None
    discord_channel_id: str | None = None

    # Telegram
    telegram_token: str | None = None
    telegram_chat_id: str | None = None

    # Matrix
    matrix_homeserver: str | None = None
    matrix_access_token: str | None = None
    matrix_room_id: str | None = None

    # Slack
    slack_bot_token: str | None = None
    slack_channel_id: str | None = None

    # Email (Gmail)
    gmail_email: str | None = None
    gmail_app_password: str | None = None

    # Mastodon
    mastodon_instance: str | None = None
    mastodon_hashtag: str | None = None
    mastodon_access_token: str | None = None

    # iMessage (macOS only)
    imessage_db_path: str | None = None

    # WhatsApp: the Mac app's ChatStorage.sqlite, or the one in an iPhone backup
    whatsapp_db_path: str | None = None

    # Apple Notes: Notes' NoteStore.sqlite on a Mac
    notes_db_path: str | None = None

    # Signal Desktop: its database key, read from the OS secret store at Connect
    signal_db_key: str | None = None

    def configured_connectors(self) -> list[str]:
        """Return names of connectors that have sufficient config to operate."""
        import sys
        connectors: list[str] = []
        if self.discord_token and self.discord_channel_id:
            connectors.append("discord")
        if self.telegram_token:
            connectors.append("telegram")
        if self.matrix_homeserver and self.matrix_access_token and self.matrix_room_id:
            connectors.append("matrix")
        if self.slack_bot_token and self.slack_channel_id:
            connectors.append("slack")
        if self.gmail_email and self.gmail_app_password:
            connectors.append("email")
        if self.mastodon_instance or self.mastodon_hashtag:
            connectors.append("mastodon")
        if sys.platform == "darwin" and self.imessage_db_path:
            connectors.append("imessage")
        if self.whatsapp_db_path:
            connectors.append("whatsapp")
        if self.notes_db_path:
            connectors.append("notes")
        if self.signal_db_key:
            connectors.append("signal")
        return connectors


_config: Config | None = None


def get_config() -> Config:
    """Return the singleton Config instance, building it from env vars on first call."""
    global _config
    if _config is None:
        load_env()
        _config = Config(
            db_path=_db_path(),
            host=os.environ.get("MEMOREEI_HOST") or DEFAULT_HOST,
            port=int(os.environ.get("MEMOREEI_PORT") or DEFAULT_PORT),
            public_url=(os.environ.get("MEMOREEI_PUBLIC_URL") or "").rstrip("/") or None,
            tls_cert=os.environ.get("MEMOREEI_TLS_CERT") or None,
            tls_key=os.environ.get("MEMOREEI_TLS_KEY") or None,
            embedding_provider=os.environ.get("EMBEDDING_PROVIDER", "fastembed").lower(),
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            auto_sync=os.environ.get("AUTO_SYNC", "").lower() in ("1", "true", "yes"),
            sync_interval=int(os.environ.get("AUTO_SYNC_INTERVAL") or os.environ.get("SYNC_INTERVAL") or "300"),
            public_port=int(os.environ["MEMOREEI_PUBLIC_PORT"]) if os.environ.get("MEMOREEI_PUBLIC_PORT") else None,
            public_host=os.environ.get("MEMOREEI_PUBLIC_HOST") or "127.0.0.1",
            public_mcp_url=(os.environ.get("MEMOREEI_PUBLIC_MCP_URL") or "").rstrip("/") or None,
            public_tls_cert=os.environ.get("MEMOREEI_PUBLIC_TLS_CERT") or None,
            public_tls_key=os.environ.get("MEMOREEI_PUBLIC_TLS_KEY") or None,
            trusted_proxy=os.environ.get("MEMOREEI_TRUSTED_PROXY") or None,
            cloud_url=(os.environ.get("MEMOREEI_CLOUD_URL") or "https://auth.memoreei.com").rstrip("/"),
            cloud_tunnel_url=(os.environ.get("MEMOREEI_CLOUD_TUNNEL_URL") or "").rstrip("/") or None,
            cloud_offer=os.environ.get("MEMOREEI_CLOUD_OFFER", "1").lower() not in ("0", "false", "no", "off"),
            password_offer=os.environ.get("MEMOREEI_PASSWORD_OFFER", "1").lower() not in ("0", "false", "no", "off"),
            discord_token=os.environ.get("DISCORD_BOT_TOKEN") or None,
            discord_channel_id=os.environ.get("DISCORD_CHANNEL_ID") or None,
            telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN") or None,
            telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID") or None,
            matrix_homeserver=os.environ.get("MATRIX_HOMESERVER") or None,
            matrix_access_token=os.environ.get("MATRIX_ACCESS_TOKEN") or None,
            matrix_room_id=os.environ.get("MATRIX_ROOM_ID") or None,
            slack_bot_token=os.environ.get("SLACK_BOT_TOKEN") or None,
            slack_channel_id=os.environ.get("SLACK_CHANNEL_ID") or None,
            gmail_email=os.environ.get("GMAIL_EMAIL") or None,
            gmail_app_password=os.environ.get("GMAIL_APP_PASSWORD") or os.environ.get("GMAIL_PASSWORD") or None,
            mastodon_instance=os.environ.get("MASTODON_INSTANCE") or None,
            mastodon_hashtag=os.environ.get("MASTODON_HASHTAG") or None,
            mastodon_access_token=os.environ.get("MASTODON_ACCESS_TOKEN") or None,
            imessage_db_path=os.environ.get("IMESSAGE_DB_PATH") or None,
            whatsapp_db_path=os.environ.get("WHATSAPP_DB_PATH") or None,
            notes_db_path=os.environ.get("NOTES_DB_PATH") or None,
            signal_db_key=os.environ.get("SIGNAL_DB_KEY") or None,
        )
    return _config
