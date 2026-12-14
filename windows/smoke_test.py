"""Prove a built Windows app works: the server (import, key, serve, search, offline model,
a clean stop when asked), the tray app (starts the server, takes it down with it), and the
installer (installs per user, the CLI runs, uninstalls).

    python windows/smoke_test.py windows/build/Memoreei [windows/build/installer/Memoreei-Setup-x64.exe]

Run on Windows with any Python 3.10+ (CI's own), never the bundle's: it drives the bundle.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("SMOKE_PORT", "3697"))
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def step(what: str) -> None:
    print(f"--- {what}", flush=True)


def fail(why: str, log: Path | None = None) -> None:
    print(f"FAILED: {why}", flush=True)
    if log and log.exists():
        print(log.read_text(errors="replace")[-6000:])
    sys.exit(1)


def env_for(tree: Path, home: Path) -> dict[str, str]:
    """What Server.Prepare gives the server, and no way to the network: the model has to
    come from the bundle."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "VIRTUAL_ENV"}
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONUNBUFFERED="1",
               PYTHONPYCACHEPREFIX=str(home / "pycache"), FASTEMBED_CACHE_PATH=str(tree / "models"),
               HF_HUB_OFFLINE="1", MEMOREEI_HOME=str(home), MEMOREEI_PORT=str(PORT),
               HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9", ALL_PROXY="http://127.0.0.1:9",
               NO_PROXY="127.0.0.1,localhost")
    return env


def status(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with NO_PROXY.open(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except OSError:
        return 0, ""


def wait_listening(seconds: float, proc: subprocess.Popen | None = None) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        if status(f"http://127.0.0.1:{PORT}/admin/")[0]:
            return True
        time.sleep(0.5)
    return False


def server_pids() -> list[int]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Memoreei Server.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return [int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"Memoreei Server.exe"')]


def test_server(tree: Path, work: Path) -> None:
    server = tree / "server" / "Memoreei Server.exe"
    home = work / "home"
    env = env_for(tree, home)
    mem = lambda *args: subprocess.run([str(server), "-m", "memoreei", *args], env=env,  # noqa: E731
                                       capture_output=True, text=True, encoding="utf-8")

    step("import")
    r = mem("import", "json", str(ROOT / "data/samples/printer_conspiracy.jsonl"), "--content-field", "text",
            "--sender-field", "sender", "--timestamp-field", "ts", "--source-label", "printer_conspiracy")
    if r.returncode:
        fail(f"import: {r.stdout}{r.stderr}")
    key = next((w for w in mem("key", "create", "smoke").stdout.split() if w.startswith("mem_")), None)
    if not key:
        fail("no key created")

    step(f"serve on {PORT}")
    log = work / "serve.log"
    stop_file = work / "stop-now"
    serve_env = dict(env, MEMOREEI_PARENT_PID=str(os.getpid()), MEMOREEI_STOP_FILE=str(stop_file))
    with log.open("w") as out:
        proc = subprocess.Popen([str(server), "-m", "memoreei", "serve", "--http", "--host", "127.0.0.1",
                                 "--port", str(PORT)], env=serve_env, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    if not wait_listening(120, proc):
        fail("the server didn't start listening", log)

    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    mcp = f"http://127.0.0.1:{PORT}/mcp"
    step("no key is refused")
    if status(mcp, b"{}")[0] != 401:
        fail("expected 401 without a key", log)
    step("tools/list")
    code, body = status(mcp, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode(), headers)
    if "search_memoreei" not in body:
        fail(f"tools/list: {code} {body[:500]}", log)
    step("search (the model from the bundle, no network)")
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "search_memoreei", "arguments": {"query": "the printer is plotting against us", "limit": 3}}}
    code, body = status(mcp, json.dumps(call).encode(), headers)
    if "printer_conspiracy" not in body:
        fail(f"search: {code} {body[:500]}", log)
    step("dashboard answers on loopback")
    if status(f"http://127.0.0.1:{PORT}/admin/")[0] != 401:
        fail("expected 401 (signed out) from /admin/", log)

    step("a clean stop when the app asks")
    stop_file.write_text("")
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        proc.kill()
        fail("the server didn't stop when asked", log)
    text = log.read_text(errors="replace")
    if "asked the server to stop" not in text or "Application shutdown complete" not in text:
        fail("the server stopped, but not cleanly", log)


def test_tray(tree: Path, work: Path) -> None:
    """The tray app starts its server, and the server goes when the app does."""
    step("tray app starts the server")
    home = work / "tray-home"
    env = env_for(tree, home)
    env.pop("HTTP_PROXY"), env.pop("HTTPS_PROXY"), env.pop("ALL_PROXY")
    before = set(server_pids())
    tray = subprocess.Popen([str(tree / "Memoreei.exe"), "--login"], env=env)
    if not wait_listening(120):
        tray.kill()
        log = Path(os.environ["LOCALAPPDATA"]) / "Memoreei" / "Logs" / "memoreei.log"
        fail("the tray app's server didn't start", log)
    mine = [p for p in server_pids() if p not in before]
    if not mine:
        tray.kill()
        fail("no process called Memoreei Server.exe")
    step("the server goes with the app")
    subprocess.run(["taskkill", "/PID", str(tray.pid), "/F"], capture_output=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and any(p in server_pids() for p in mine):
        time.sleep(0.5)
    if any(p in server_pids() for p in mine):
        fail("the server outlived the tray app")


def test_installer(setup: Path, work: Path) -> None:
    step("install (per user, silently)")
    target = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Memoreei"
    r = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                        "/TASKS=addtopath", f"/LOG={work / 'install.log'}"], timeout=600)
    if r.returncode or not (target / "Memoreei.exe").exists():
        fail(f"setup exited {r.returncode}", work / "install.log")
    step("the CLI runs from the install")
    cli = subprocess.run(["cmd", "/c", str(target / "bin" / "memoreei.cmd"), "--help"], capture_output=True,
                         text=True, encoding="utf-8", errors="replace",
                         env=dict(os.environ, MEMOREEI_HOME=str(work / "cli-home")))
    if cli.returncode or "serve" not in cli.stdout:
        fail(f"memoreei --help: {cli.stdout}{cli.stderr}")
    step("uninstall")
    r = subprocess.run([str(target / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300)
    deadline = time.monotonic() + 60  # the uninstaller hands over to a copy of itself and returns
    while time.monotonic() < deadline and (target / "Memoreei.exe").exists():
        time.sleep(1)
    if (target / "Memoreei.exe").exists():
        fail("Memoreei.exe is still there after uninstalling")


def main() -> None:
    tree = Path(sys.argv[1]).resolve()
    setup = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    work = Path(tempfile.mkdtemp(prefix="memoreei-smoke-"))
    try:
        test_server(tree, work)
        test_tray(tree, work)
        if setup:
            test_installer(setup, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("smoke test passed")


if __name__ == "__main__":
    main()
