"""What the Windows app relies on: run anywhere, with Windows' registry faked."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types

import pytest

from memoreei import config
from memoreei.cloud import standing
from memoreei.service import _app


def test_pid_alive_checks_without_signalling():
    assert config.pid_alive(os.getpid())
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert not config.pid_alive(proc.pid)


def test_dates_have_no_padding_and_no_platform_only_format():
    assert standing._date(1767225600) == "1 January 2026"


@pytest.fixture
def windows_app(monkeypatch, tmp_path):
    """The server as Memoreei.exe runs it, with HKCU's Run key in a dict."""
    run: dict[str, str] = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake = types.SimpleNamespace(
        HKEY_CURRENT_USER="HKCU", REG_SZ=1,
        OpenKey=lambda root, path: Key(),
        CreateKey=lambda root, path: Key(),
        QueryValueEx=lambda key, name: (run[name], 1) if name in run else (_ for _ in ()).throw(FileNotFoundError()),
        SetValueEx=lambda key, name, _, kind, value: run.__setitem__(name, value),
        DeleteValue=lambda key, name: run.pop(name) if name in run else (_ for _ in ()).throw(FileNotFoundError()),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(_app.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("MEMOREEI_APP_EXECUTABLE", r"C:\Users\z\AppData\Local\Programs\Memoreei\Memoreei.exe")
    return run


def test_start_at_login_is_the_run_value(windows_app, tmp_path):
    assert not _app.start_at_login()
    _app.set_start_at_login(True)
    assert windows_app["Memoreei"] == r'"C:\Users\z\AppData\Local\Programs\Memoreei\Memoreei.exe" --login'
    assert _app.start_at_login()
    assert (tmp_path / "Memoreei" / "App" / "start-at-login-decided").exists()
    _app.set_start_at_login(False)
    assert not _app.start_at_login()
    _app.set_start_at_login(False)  # already off: no error


def test_quit_flag_and_log_are_in_local_appdata(windows_app, tmp_path):
    _app.request_quit()
    assert (tmp_path / "Memoreei" / "App" / "quit-requested").exists()
    assert _app.log_path() == tmp_path / "Memoreei" / "Logs" / "memoreei.log"


def test_notifications_are_handed_to_the_app_whole(windows_app, tmp_path):
    assert _app.notify("Memoreei: approve a sign-in?", "Claude wants to use memoreei")
    folder = tmp_path / "Memoreei" / "App" / "notify"
    (note,) = folder.iterdir()
    assert note.suffix == ".json"
    assert json.loads(note.read_text(encoding="utf-8"))["title"] == "Memoreei: approve a sign-in?"


def test_no_app_no_notification(windows_app, monkeypatch, tmp_path):
    monkeypatch.delenv("MEMOREEI_APP_EXECUTABLE")
    assert not _app.notify("t", "b")
    assert not (tmp_path / "Memoreei" / "App" / "notify").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="the real Win32 calls")
def test_windows_calls_answer():
    from memoreei import awake
    from memoreei.search import people

    assert awake.windows_on_mains() in (True, False, None)
    assert isinstance(people._windows_display_name(), str)
    argv = awake.command("win32", os.getpid())
    held = subprocess.run(argv[:3] + ["999999"], timeout=30)  # a pid that isn't there: ends at once
    assert held.returncode == 0
