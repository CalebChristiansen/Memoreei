# Memoreei for Windows

The Windows app: a tray app (C#) that runs `memoreei serve --http` as a child, with its
own Python and every dependency beside it, installed by an Inno Setup wizard. Users never
see a terminal. The Windows twin of [`macos/`](../macos/README.md).

```bash
windows/build.sh [--installer]                       # Git Bash on Windows, with uv, the .NET SDK, Inno Setup
python windows/smoke_test.py windows/build/Memoreei [windows/build/installer/Memoreei-Setup-x64.exe]
windows/lock.sh [--check]                            # re-pin, or prove the pins still fit (runs anywhere)
```

CI (`.github/workflows/windows.yml`) builds the installer on `windows-latest`, runs the
smoke test (server, tray app, install, CLI, uninstall), and on a tag `release.yml`
attaches `Memoreei-Setup-x64.exe` to the GitHub Release. `ci.yml` runs the Python test
suite on Windows too.

## How it fits together

| Piece | Why |
|---|---|
| `Memoreei.exe` (`Memoreei/*.cs`, .NET Framework 4.8) | The tray icon and its menu. 4.8 ships with every Windows 10 and 11, so the exe is small and needs no runtime. One copy at a time (mutex `Local\Memoreei.Tray`, which the installer also uses to close it before an update). |
| `server\Memoreei Server.exe` | python-build-standalone's `python.exe`, renamed, with its version resource rewritten by rcedit: Windows Firewall's question and Task Manager say "Memoreei Server", not "Python". |
| `server\Lib\site-packages` | memoreei and `requirements.lock`, installed with `uv pip install --target`. |
| `models\` | The fastembed model, so search works offline. The app sets `HF_HUB_OFFLINE`. |
| `bin\memoreei.cmd` | The CLI, on the same Python and home. The installer can add `bin` to the user's PATH. |
| HKCU `…\CurrentVersion\Run` value `Memoreei` | "Start at login": the exe with `--login`. The dashboard's switch writes the same value (`service/_app.py`). |
| `/admin` in the Python package | All setup screens. The app only signs you in (`memoreei admin-url`) and opens the browser. |

Per person, outside the install: `%LOCALAPPDATA%\Memoreei` is the home (`config.env`,
`memoreei.db`, `memoreei.key`), with `Logs\memoreei.log`, `Cache\pycache` (bytecode is
compiled on first run rather than shipped) and `App\` (the quit request, the setup and
start-at-login flags, and `notify\`, where the server drops notifications for the tray
to show).

The app talks to its server the way the Mac app does: environment variables going in
(`MEMOREEI_APP`, `MEMOREEI_APP_EXECUTABLE`, `MEMOREEI_PARENT_PID`), files coming back.
Two are Windows' own: `MEMOREEI_STOP_FILE`, which the app creates to ask for a clean
stop (a process without a console can't be sent Ctrl+C or SIGTERM), and the `notify\`
folder. The server also stops by itself within seconds of the app going away.

## First start

The server listens on 127.0.0.1 until the welcome window is closed: listening beyond the
computer is what makes Windows Firewall ask, and the window says so first. It also asks
whether to start at login (on by default). There's no Full Disk Access step: Windows has
nothing like it, and a user's process reads that user's AppData freely, Signal's
included (its key is DPAPI-sealed for the same account).

## Gmail

There's no Apple Mail on Windows to read, so Gmail accounts are added on the dashboard's
Email page with an App Password each (`connectors/mail/imap.py`): memoreei signs in
read-only and reads `[Gmail]/All Mail`. Several accounts, as on the Mac.

## Signing

Unsigned for now: SmartScreen shows *Windows protected your PC* (**More info → Run
anyway**) once per download. Unlike the Mac, an unsigned update costs nothing else: the
firewall's answer is kept by path, and there's no access to switch back on. Azure
Trusted Signing is the inexpensive way to sign it later; sign `Memoreei.exe`,
`Memoreei Server.exe` and the installer.
