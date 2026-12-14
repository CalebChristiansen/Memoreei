#!/bin/bash
# Regenerate windows/requirements.lock: every dependency of memoreei, pinned, for the
# Windows app.
#
#   windows/lock.sh           re-resolve from scratch (picks up new releases)
#   windows/lock.sh --check   only prove the lock still satisfies pyproject.toml (what CI
#                             runs; it never changes a pin)
#
# x86_64 only: Windows on Arm runs the x64 build under emulation. --only-binary keeps the
# resolver to versions with a Windows wheel. Runs anywhere uv does.
set -euo pipefail
cd "$(dirname "$0")/.."
UV=${UV:-uv}
common=(--only-binary :all: --python-version 3.12 --no-header --no-annotate -q
        --python-platform x86_64-pc-windows-msvc)

if [ "${1:-}" != --check ]; then
  "$UV" pip compile pyproject.toml "${common[@]}" -o windows/requirements.lock
fi

check=$(mktemp)
trap 'rm -f "$check"' EXIT
"$UV" pip compile pyproject.toml -c windows/requirements.lock "${common[@]}" -o "$check"
if ! diff -q --strip-trailing-cr windows/requirements.lock "$check" >/dev/null; then
  echo "x86_64-pc-windows-msvc resolves differently from windows/requirements.lock; run windows/lock.sh:" >&2
  diff --strip-trailing-cr windows/requirements.lock "$check" >&2
  exit 1
fi
echo "windows/requirements.lock: $(grep -c '==' windows/requirements.lock) packages"
