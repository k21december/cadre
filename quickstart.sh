#!/usr/bin/env bash
# Set up Cadre and run an offline demo. No API keys required.
set -euo pipefail

ROOT="$(cd "$(dirname "$BASH_SOURCE")" && pwd)"
cd "$ROOT"
VENV="$ROOT/klaus/.venv"
PY="$VENV/bin/python"

TMP="$(mktemp -d "/tmp/cadre-quickstart.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

fail() {
  echo "Cadre quickstart: $*" >&2
  exit 1
}

echo "Cadre quickstart"
if [ ! -d "$VENV" ]; then
  BASE="python3"
  if [ -n "$(printenv PYTHON || true)" ]; then BASE="$PYTHON"; fi
  command -v "$BASE" >/dev/null 2>&1 || fail "Python 3.11 or newer is required (python3 not found)."
  "$BASE" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || fail "Python 3.11 or newer is required."
  echo "Creating virtual environment in klaus/.venv ..."
  "$BASE" -m venv "$VENV" || fail "Could not create a virtual environment. On Debian/Ubuntu, install python3-venv."
fi
[ -x "$PY" ] || fail "klaus/.venv exists but has no Python. Move it aside and run ./quickstart.sh again."
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || fail "klaus/.venv needs Python 3.11 or newer."

ready() {
  [ -x "$VENV/bin/klaus" ] && (cd "$TMP" && "$PY" - "$ROOT") <<'PYCHECK'
import sys
from pathlib import Path

try:
    import dotenv, jsonschema, openai, opentelemetry.sdk.trace, evals.runner, klaus.cli
    import numpy, playwright, mcp, requests, fastapi, redis, discord
except Exception:
    sys.exit(1)
root = Path(sys.argv[1]).resolve()
sys.exit(0 if Path(klaus.cli.__file__).resolve().is_relative_to(root / "klaus") else 1)
PYCHECK
}

export PYTHONDONTWRITEBYTECODE=1
if ready >/dev/null 2>&1; then
  echo "Using existing virtual environment in klaus/.venv."
else
  echo "Installing Klaus and its demo dependencies (first run only) ..."
  if ! "$PY" -m pip install --disable-pip-version-check -q \
      -r "$ROOT/klaus/requirements.txt" -e "$ROOT/klaus" >"$TMP/install.log" 2>&1; then
    cat "$TMP/install.log" >&2
    fail "Dependency installation failed."
  fi
  ready || fail "Installation finished, but Klaus could not be imported."
fi

"$PY" "$ROOT/scripts/quickstart_demo.py"

if [ -n "$(printenv CADRE_SETUP || true)" ]; then
  exit 0
fi

cat <<'NEXT'

Next steps:
  klaus/.venv/bin/python jarvis/bus.py add klaus "What is 17 * 23?"
  klaus/.venv/bin/python jarvis/bus.py add dume "Label this: the nightly build failed"
  klaus/.venv/bin/python jarvis/bus.py run
  klaus/.venv/bin/python jarvis/bus.py list
NEXT
