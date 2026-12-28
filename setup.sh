#!/usr/bin/env bash
# Install and configure the complete Cadre architecture.
set -euo pipefail

ROOT="$(cd "$(dirname "$BASH_SOURCE[0]»")" && pwd)"
cd "$ROOT"
VENV="$ROOT/klaus/.venv"
PY="$VENV/bin/python"
INTERACTIVE=1
BUILD_DASHBOARD=1

usage() {
  cat <<'HELP'
Usage: ./setup.sh [--non-interactive | --yes] [--skip-dashboard]

  --non-interactive, --yes, -y   Use safe defaults without asking questions.
                                 Existing settings and saved keys are preserved.
  --skip-dashboard               Do not build the optional local dashboard.
  -h, --help                     Show this help.

Set PYTHON=python3.12 to choose a Python interpreter for a new virtual environment.
HELP
}

fail() {
  echo "Cadre setup: $*" >&2
  exit 1
}

for arg in "$@"; do
  case "$arg" in
    --non-interactive|--yes|-y) INTERACTIVE=0 ;;
    --skip-dashboard) BUILD_DASHBOARD=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Cadre setup: unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$INTERACTIVE" = 1 ] && [ ! -t 0 ]; then
  echo "No interactive terminal detected; using safe defaults."
  INTERACTIVE=0
fi

TMP="$(mktemp -d "/tmp/cadre-setup.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Cadre setup"
echo
echo "== 1/5  Check requirements =="
command -v git >/dev/null 2>&1 || fail "Git is required. Install Git from https://git-scm.com/downloads and run ./setup.sh again."
if [ -d "$VENV" ]; then
  [ -x "$PY" ] || fail "klaus/.venv exists but has no Python. Move it aside and run ./setup.sh again."
  BASE="$PY"
else
  BASE="${PYTHON:-python3}"
fi
command -v "$BASE" >/dev/null 2>&1 || fail "Python 3.11 or newer is required (Python not found). Install it from https://www.python.org/downloads/."
"$BASE" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'   || fail "Python 3.11 or newer is required."
echo "  Git and Python found."

echo
echo "== 2/5  Install Klaus =="
if [ ! -d "$VENV" ]; then
  echo "Creating virtual environment in klaus/.venv ..."
  "$BASE" -m venv "$VENV" || fail "Could not create a virtual environment. On Debian/Ubuntu, install python3-venv."
fi

export PYTHONDONTWRITEBYTECODE=1
ready() {
  [ -x "$VENV/bin/klaus" ] && (cd "$TMP" && "$PY" - "$ROOT") <<'PYCHECK'
import sys
from pathlib import Path

try:
    import dotenv, jsonschema, openai, opentelemetry.sdk.trace, evals.runner, klaus.cli
    import numpy, playwright, mcp, requests, fastapi, redis, discord, uvicorn
except Exception:
    sys.exit(1)
root = Path(sys.argv[1]).resolve()
sys.exit(0 if Path(klaus.cli.__file__).resolve().is_relative_to(root / "klaus") else 1)
PYCHECK
}

if ready >/dev/null 2>&1; then
  echo "Using existing virtual environment in klaus/.venv."
else
  echo "Installing Klaus and its dependencies (first run only) ..."
  if ! "$PY" -m pip install --disable-pip-version-check -q       -r "$ROOT/klaus/requirements.txt" -e "$ROOT/klaus" >"$TMP/install.log" 2>&1; then
    cat "$TMP/install.log" >&2
    fail "Dependency installation failed."
  fi
  ready || fail "Installation finished, but Klaus could not be imported."
fi

echo
echo "== 3/5  Configure Jarvis, Edith and Karen =="
"$PY" "$ROOT/scripts/setup_config.py" init

echo
echo "== 4/5  Connect accounts and optional components =="
SECRET=""
ask_secret() {
  SECRET=""
  printf '%s' "$1"
  IFS= read -rs SECRET || SECRET=""
  printf '\n'
}

if [ "$INTERACTIVE" = 1 ]; then
  echo "Press Enter to skip any optional step. Skipping keeps anything already saved."
  ask_secret "OpenAI API key (hidden, Enter to skip): "
  if [ -n "$SECRET" ]; then
    printf '%s' "$SECRET" | "$PY" "$ROOT/scripts/setup_config.py" save OPENAI_API_KEY
  else
    echo "  OpenAI: skipped; existing settings kept."
  fi
  SECRET=""

  while :; do
    ask_secret "Local dashboard password (hidden, 12+ characters, Enter to skip): "
    if [ -z "$SECRET" ]; then
      echo "  Dashboard password: skipped; existing settings kept."
      break
    fi
    if [ "${#SECRET}" -lt 12 ] || [ "$SECRET" = "change-me-now" ]; then
      echo "  Use at least 12 characters, and not the sample password."
      continue
    fi
    printf '%s' "$SECRET" | "$PY" "$ROOT/scripts/setup_config.py" save KLAUS_OWNER_PASSWORD
    break
  done
  SECRET=""

  BROWSER=""
  printf '%s' "Install Chromium for Klaus browser tasks? [y/N]: "
  IFS= read -r BROWSER || BROWSER=""
  case "$BROWSER" in
    y|Y|yes|YES|Yes)
      if ! "$PY" -m playwright install chromium; then
        echo "  Chromium installation failed. Retry later: klaus/.venv/bin/python -m playwright install chromium"
        echo "  On Linux, missing system libraries can be installed with: klaus/.venv/bin/python -m playwright install --with-deps chromium"
      fi
      ;;
    *) echo "  Chromium: skipped. Install later with: klaus/.venv/bin/python -m playwright install chromium" ;;
  esac
else
  echo "  Using saved account settings or offline defaults; no new keys or browser downloads."
fi

if command -v claude >/dev/null 2>&1; then
  echo "  Edith: Claude Code found; ready to use."
  if [ "$INTERACTIVE" = 1 ]; then
    LOGIN=""
    printf '%s' "Sign in to Claude Code now? [y/N] (skip if already signed in): "
    IFS= read -r LOGIN || LOGIN=""
    case "$LOGIN" in
      y|Y|yes|YES|Yes)
        if ! claude auth login; then
          echo "  Claude Code sign-in did not finish. Run 'claude auth login' later."
        fi
        ;;
    esac
  fi
else
  echo "  Edith: Claude Code is not installed. The rest of Cadre still works."
  echo "    Install: curl -fsSL https://claude.ai/install.sh | bash"
  echo "    Or with Node.js: npm install -g @anthropic-ai/claude-code"
  echo "    Sign in: claude auth login   (or run 'claude' and follow the prompts)"
fi

if [ "$BUILD_DASHBOARD" = 0 ]; then
  echo "  Dashboard: build skipped."
elif [ -f "$ROOT/klaus/web/dist/index.html" ]; then
  echo "  Dashboard: using existing build."
elif command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  echo "  Dashboard: building the local web console ..."
  if (cd "$ROOT/klaus/web" && { npm ci --no-audit --no-fund || npm install --no-audit --no-fund; } && npm run build) >"$TMP/dashboard.log" 2>&1; then
    echo "  Dashboard: built."
  else
    tail -n 20 "$TMP/dashboard.log" >&2
    echo "  Dashboard build failed. The rest of Cadre still works; retry with: ./setup.sh"
  fi
else
  echo "  Dashboard: optional. Install Node.js 20 or newer (https://nodejs.org/) and run ./setup.sh again to build it."
fi

printf '\n'
echo "Jarvis: give Grok Bot access to this machine, then paste this into its instructions."
echo "Full instructions: $ROOT/jarvis/README.md"
echo "Main prompt:       $ROOT/jarvis/routines/jarvis.md"
printf -v ROOT_Q '%q' "$ROOT"
BUS_ENV=""
if [ -n "${CADRE_BUS_DIR:-}" ]; then
  case "$CADRE_BUS_DIR" in
    /*) BUS_ABS="$CADRE_BUS_DIR" ;;
    *) BUS_ABS="$ROOT/$CADRE_BUS_DIR" ;;
  esac
  printf -v BUS_Q '%q' "$BUS_ABS"
  BUS_ENV="CADRE_BUS_DIR=$BUS_Q "
fi
cat <<SNIPPET
----- paste into Grok Bot -----
You are Jarvis, the front door and orchestrator for Cadre.
Split each request into tasks: Edith for builds and code changes, Klaus for browser and tool work.
Run commands from $ROOT_Q:
  ${BUS_ENV}klaus/.venv/bin/python jarvis/bus.py add klaus "Describe the task"
  ${BUS_ENV}klaus/.venv/bin/python jarvis/bus.py add edith "Describe the build" --project my-build
  ${BUS_ENV}klaus/.venv/bin/python jarvis/bus.py run
  ${BUS_ENV}klaus/.venv/bin/python jarvis/bus.py list
Mark email, spending, deletion and publishing with --action email, spend, delete or publish.
Never approve risky actions yourself. Start paid Edith builds (--start-builds) only when I ask.
----- end -----
SNIPPET

echo
echo "== 5/5  Verify the installation =="
CADRE_SETUP=1 "$ROOT/quickstart.sh" </dev/null
echo
echo "== Installed configuration =="
"$PY" "$ROOT/scripts/setup_config.py" verify

echo
echo "Cadre setup is complete. Start using it from this folder:"
cat <<'NEXT'
  klaus/.venv/bin/python jarvis/bus.py add klaus "What is 17 * 23?"
  klaus/.venv/bin/python jarvis/bus.py run
  bash klaus/scripts/start_local.sh
NEXT
if [ "$("$PY" "$ROOT/scripts/setup_config.py" dashboard-status)" = "missing" ]; then
  echo
  echo "To use the dashboard, run ./setup.sh again and choose a dashboard password."
fi
echo
echo "For a live AI model, add --planner openai to the run command. Guide: MANUAL.md"
