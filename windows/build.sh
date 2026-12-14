#!/bin/bash
# Build the Windows app and its installer.
#
#   windows/build.sh [--wheel dist/memoreei-X.whl] [--installer]
#
# Runs in Git Bash on Windows (GitHub's windows-latest has everything: uv is set up by
# the workflow, the .NET SDK and Inno Setup are on the image). The tree it makes is what
# the installer copies to %LOCALAPPDATA%\Programs\Memoreei:
#
#   Memoreei.exe                  the tray app (windows/Memoreei, C#, .NET Framework 4.8)
#   server\Memoreei Server.exe    python-build-standalone CPython, renamed, with its
#                                 version resource saying "Memoreei Server", so Windows
#                                 Firewall and Task Manager name it rather than "Python"
#   server\Lib\site-packages\     memoreei + windows/requirements.lock
#   models\                       the fastembed model, so search works offline
#   bin\memoreei.cmd              the CLI, for a terminal (the installer can add bin to PATH)
#
# Bytecode isn't shipped (it would add 130 MB): the app points PYTHONPYCACHEPREFIX at
# %LOCALAPPDATA%\Memoreei\Cache and it's compiled there on first run.
set -euo pipefail

WHEEL=""
MAKE_INSTALLER=0
while [ $# -gt 0 ]; do
  case "$1" in
    --wheel) WHEEL=$2; shift 2 ;;
    --installer) MAKE_INSTALLER=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

PYTHON_VERSION=3.12.14
PBS_RELEASE=20260924
PBS_FILE="cpython-${PYTHON_VERSION}+${PBS_RELEASE}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
PBS_SHA=c5bf8edfe858c1df9891be498b5bbc8761d383df5b9790658b088fea4870433a
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/${PBS_FILE/+/%2B}"
RCEDIT_URL=https://github.com/electron/rcedit/releases/download/v2.0.0/rcedit-x64.exe
RCEDIT_SHA=3e7801db1a5edbec91b49a24a094aad776cb4515488ea5a4ca2289c400eade2a

ROOT=$(cd "$(dirname "$0")/.." && pwd)
UV=${UV:-uv}
OUT="$ROOT/windows/build"
CACHE="$OUT/cache"
TREE="$OUT/Memoreei"
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml")
NUMERIC=$(echo "$VERSION" | sed 's/^\([0-9.]*\).*/\1/')  # file versions are numbers only

step() { printf '\n==> %s\n' "$*"; }
fetch() {  # url sha file
  if [ ! -f "$CACHE/$3" ]; then
    curl -sSLf -o "$CACHE/$3.part" "$1"
    mv "$CACHE/$3.part" "$CACHE/$3"
  fi
  echo "$2  $CACHE/$3" | sha256sum -c - >/dev/null
}

rm -rf "$TREE" "$OUT/installer"
mkdir -p "$TREE" "$CACHE"

step "Python $PYTHON_VERSION"
fetch "$PBS_URL" "$PBS_SHA" "$PBS_FILE"
tar xzf "$CACHE/$PBS_FILE" -C "$OUT"
mv "$OUT/python" "$TREE/server"
SERVER="$TREE/server"
mv "$SERVER/python.exe" "$SERVER/Memoreei Server.exe"
# Tk, IDLE, the test suite, pip, headers: never used by a server, and a third of the size.
rm -rf "$SERVER"/{pythonw.exe,tcl,include,libs,Scripts} \
  "$SERVER/Lib"/{tkinter,idlelib,turtledemo,test,ensurepip,lib2to3} "$SERVER/Lib/site-packages"/* \
  "$SERVER/DLLs"/{_tkinter.pyd,tcl86t.dll,tk86t.dll}

step "Naming the server"
fetch "$RCEDIT_URL" "$RCEDIT_SHA" rcedit-x64.exe
"$CACHE/rcedit-x64.exe" "$SERVER/Memoreei Server.exe" \
  --set-version-string FileDescription "Memoreei Server" \
  --set-version-string ProductName "Memoreei" \
  --set-version-string InternalName "Memoreei Server" \
  --set-version-string OriginalFilename "Memoreei Server.exe" \
  --set-version-string CompanyName "Memoreei" \
  --set-file-version "$NUMERIC" --set-product-version "$VERSION" \
  --set-icon "$ROOT/windows/Memoreei/Memoreei.ico"
"$SERVER/Memoreei Server.exe" -c "import sys; print('the bundled Python runs:', sys.version.split()[0])"

step "memoreei $VERSION and its locked dependencies"
if [ -z "$WHEEL" ]; then
  "$UV" build -q --wheel -o "$OUT/wheel" "$ROOT"
  WHEEL=$(ls "$OUT"/wheel/memoreei-*.whl)
fi
install=("$UV" pip install -q --target "$SERVER/Lib/site-packages" --python-version 3.12
         --python-platform x86_64-pc-windows-msvc --only-binary :all:)
"${install[@]}" -r "$ROOT/windows/requirements.lock"
"${install[@]}" --no-deps "$WHEEL"
rm -rf "$SERVER/Lib/site-packages/bin" "$SERVER/Lib/site-packages/Scripts"
# onnxruntime requires sympy (and so mpmath) only for its offline model tools; inference
# never imports it. 77 MB.
rm -rf "$SERVER/Lib/site-packages"/{sympy,mpmath}{,-*.dist-info}

step "Embedding model"
# The bundled Python itself downloads it: fastembed lays out its cache the same everywhere.
MODEL=$(sed -n 's/^ *MODEL_NAME = "\(BAAI[^"]*\)".*/\1/p' "$ROOT/src/memoreei/search/embeddings.py")
FASTEMBED_CACHE_PATH="$(cygpath -w "$TREE/models")" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
  "$SERVER/Memoreei Server.exe" -c "from fastembed import TextEmbedding; TextEmbedding(model_name='$MODEL')"
rm -rf "$TREE/models"/*.lock "$TREE/models"/.locks "$TREE/models"/tmp
find "$SERVER" -name __pycache__ -type d -prune -exec rm -rf {} +

step "Tray app"
dotnet build "$ROOT/windows/Memoreei/Memoreei.csproj" -c Release -nologo -v quiet \
  -p:Version="$NUMERIC" -p:InformationalVersion="$VERSION" -o "$OUT/tray"
cp "$OUT/tray/Memoreei.exe" "$TREE/Memoreei.exe"
cp "$OUT/tray/Memoreei.exe.config" "$TREE/Memoreei.exe.config" 2>/dev/null || true

step "CLI"
mkdir -p "$TREE/bin"
# The same Python and home the app uses; MEMOREEI_HOME and the rest can still be set.
cat > "$TREE/bin/memoreei.cmd" <<'CMD'
@echo off
setlocal
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
if not defined PYTHONPYCACHEPREFIX set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\Memoreei\Cache\pycache"
if not defined FASTEMBED_CACHE_PATH set "FASTEMBED_CACHE_PATH=%~dp0..\models"
if not defined HF_HUB_OFFLINE set "HF_HUB_OFFLINE=1"
"%~dp0..\server\Memoreei Server.exe" -m memoreei %*
CMD
cp "$ROOT/LICENSE" "$TREE/LICENSE.txt"

du -sh "$TREE" | awk '{print "app: "$1}'

if [ "$MAKE_INSTALLER" = 1 ]; then
  step "Installer"
  ISCC=$(command -v iscc || true)
  for guess in "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" "/c/Program Files/Inno Setup 6/ISCC.exe"; do
    [ -z "$ISCC" ] && [ -f "$guess" ] && ISCC=$guess
  done
  if [ -z "$ISCC" ]; then
    choco install innosetup -y --no-progress >/dev/null
    ISCC="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
  fi
  # MSYS2_ARG_CONV_EXCL: Git Bash would otherwise take /D… for a path and rewrite it.
  MSYS2_ARG_CONV_EXCL='*' "$ISCC" /Qp "/DAppVersion=$VERSION" "/DNumericVersion=$NUMERIC" \
    "/DSourceDir=$(cygpath -w "$TREE")" "/DOutputDir=$(cygpath -w "$OUT/installer")" \
    "/DIconFile=$(cygpath -w "$ROOT/windows/Memoreei/Memoreei.ico")" \
    "$(cygpath -w "$ROOT/windows/Memoreei.iss")"
  ls -la "$OUT/installer"
fi
