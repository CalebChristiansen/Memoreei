"""The desktop app's switches, for the dashboard its server serves.

Two apps run memoreei this way: Memoreei.app on a Mac (macos/Memoreei) and Memoreei.exe
on Windows (windows/Memoreei). Each sets MEMOREEI_APP_EXECUTABLE for its server, and
each keeps "Start at login" and the quit flag where this module looks for them.

The Mac app (macos/Memoreei) runs this server as its child and owns "Start at login": a
LaunchAgent whose program is the app's own executable. The dashboard flips the same
switch by writing or removing the same file, as LaunchAgent.swift does, and the app's
menu reads that file each time it opens, so the two can't disagree. Stopping works by
asking: a flag file the app checks when its server exits, telling it the exit was
wanted and the whole app should quit, rather than a crash to restart after.

The Windows app works the same way, with Windows' own places: "Start at login" is a
value under HKCU's Run key, naming the app's executable, which the app's menu reads too;
its state folder is %LOCALAPPDATA%\\Memoreei\\App; and it shows the notifications the
server drops in that folder's ``notify`` directory, since only the app has a tray icon
to show them from.
"""
from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

BUNDLE_ID = "cafe.caleb.Memoreei"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Memoreei"


def executable() -> str | None:
    """The app's own executable, which Memoreei.app passes its server. None outside it."""
    return os.environ.get("MEMOREEI_APP_EXECUTABLE") or None


def available() -> bool:
    return executable() is not None


def _library() -> Path:
    return Path.home() / "Library"


def _windows_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Memoreei"


def state_dir() -> Path:
    """Per user, whatever the home: the app's flags (the Mac's Caches/Memoreei)."""
    if sys.platform == "win32":
        return _windows_root() / "App"
    return _library() / "Caches" / "Memoreei"


def launch_agent_path() -> Path:
    return _library() / "LaunchAgents" / f"{BUNDLE_ID}.plist"


def quit_flag() -> Path:
    """Signals.quitRequested in the app: in its state folder, whatever the home."""
    return state_dir() / "quit-requested"


def start_at_login() -> bool:
    if sys.platform == "win32":
        return _run_value() is not None
    return launch_agent_path().exists()


def _run_value() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return str(winreg.QueryValueEx(key, RUN_VALUE)[0])
    except OSError:
        return None


def _set_run_value(on: bool) -> None:
    """As Startup.cs in the Windows app does: the app's own executable, with --login so it
    starts quietly in the tray rather than opening the dashboard."""
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, f'"{executable()}" --login')
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def set_start_at_login(on: bool) -> None:
    """As LaunchAgent.write() and remove() do. Turning it off leaves the loaded job alone
    until the next login: unloading it now would stop the app if launchd started it."""
    if sys.platform == "win32":
        _set_run_value(on)
        _mark_decided()
        return
    path = launch_agent_path()
    if not on:
        path.unlink(missing_ok=True)
    else:
        env = {"MEMOREEI_LAUNCHD": "1"}
        # The app always tells its server where home is; the agent only needs it when
        # it isn't the default (a development home).
        home = os.environ.get("MEMOREEI_HOME")
        if home and Path(home) != _library() / "Application Support" / "Memoreei":
            env["MEMOREEI_HOME"] = home
        log = str(_library() / "Logs" / "Memoreei" / "app.log")
        plist = {
            "Label": BUNDLE_ID,
            "ProgramArguments": [executable()],
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "LimitLoadToSessionType": "Aqua",
            "ProcessType": "Interactive",
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("wb") as f:
            plistlib.dump(plist, f)
        tmp.replace(path)
    _mark_decided()


def _mark_decided() -> None:
    """The user has chosen, so the app won't turn it on for them after the first grant."""
    if sys.platform == "win32":
        state_dir().mkdir(parents=True, exist_ok=True)
        (state_dir() / "start-at-login-decided").touch()
        return
    subprocess.run(["defaults", "write", BUNDLE_ID, "startAtLoginDecided", "-bool", "true"],
                   capture_output=True)


def request_quit() -> None:
    """Tell the app that its server's coming exit is a request to quit, not a crash."""
    flag = quit_flag()
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.touch()


def log_path() -> Path:
    if sys.platform == "win32":
        return _windows_root() / "Logs" / "memoreei.log"
    return _library() / "Logs" / "Memoreei" / "memoreei.log"


def notify(title: str, body: str) -> bool:
    """Windows: hand a notification to the app, which shows it from its tray icon.

    One small JSON file per notification, written whole then renamed, so the app never
    reads half of one. False where there's no app to show it.
    """
    if not available():
        return False
    folder = state_dir() / "notify"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns()}-{os.getpid()}"
    tmp = folder / f"{name}.tmp"
    tmp.write_text(json.dumps({"title": title, "body": body}), encoding="utf-8")
    tmp.replace(folder / f"{name}.json")
    return True


def log_tail(lines: int = 300) -> str:
    try:
        with log_path().open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - lines * 400))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])
