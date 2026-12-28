#!/usr/bin/env bash
# Install and configure the complete Cadre architecture.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
VENV="$ROOT/klaus/.venv"
PY="$VENV/bin/python"
INTERACTIVE=1

usage() {
  cat <<'HELP'
Usage: ./setup.sh [--non-interactive | --yes]

  --non-interactive, --yes, -y   Use safe defaults without asking questions.
                                 Existing settings and saved keys are preserved.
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

python_fail() {
  cat >&2 <<'PYHELP'
Cadre setup: Python 3.11 or newer is required.
PYHELP
  echo "  $*" >&2
  cat >&2 <<'PYHELP'

Install a newer Python, then run ./setup.sh again.

macOS:
  Homebrew:    brew install python@3.12
  python.org:  download the macOS installer from https://www.python.org/downloads/macos/
  Then run:    PYTHON=python3.12 ./setup.sh

Windows:
  winget:      winget install --id Python.Python.3.12 -e
  python.org:  download the Windows installer from https://www.python.org/downloads/windows/
               and check "Add python.exe to PATH".
  WSL (recommended; Cadre runs on Linux and macOS):
               wsl --install
               Then open Ubuntu, install Python with the Linux commands below,
               clone Cadre inside WSL, and run ./setup.sh there.

Linux:
  Debian/Ubuntu (apt):
               sudo apt update
               sudo apt install -y python3 python3-venv python3-pip
               On Ubuntu 22.04, install Python 3.12 from the deadsnakes PPA:
               sudo apt install -y software-properties-common
               sudo add-apt-repository -y ppa:deadsnakes/ppa
               sudo apt update
               sudo apt install -y python3.12 python3.12-venv python3.12-dev
  Fedora (dnf):
               sudo dnf install -y python3.12 python3.12-pip
  pyenv (https://github.com/pyenv/pyenv#installation):
               pyenv install 3.12.12
               pyenv global 3.12.12
               pyenv rehash

If the new Python is installed under another name, run:
  PYTHON=python3.12 ./setup.sh
PYHELP
  if [ -d "$VENV" ]; then
    echo "  The existing klaus/.venv uses an unsupported Python. Move it aside first: mv klaus/.venv klaus/.venv.old" >&2
  fi
  exit 1
}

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
command -v "$BASE" >/dev/null 2>&1 || python_fail "Python not found: $BASE"
"$BASE" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || python_fail "Found unsupported Python: $("$BASE" --version 2>&1) ($BASE)"
echo "  Git and Python found."

echo
echo "== 2/5  Install Cadre and its dependencies =="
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
    import numpy, playwright, mcp, requests, fastapi, redis, uvicorn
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
echo "== 3/5  Create local settings =="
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
  echo "No API key is required to try Cadre offline."
  echo "Press Enter to skip any optional step. Skipping keeps anything already saved."
  ask_secret "OpenAI API key (hidden, Enter to skip): "
  if [ -n "$SECRET" ]; then
    printf '%s' "$SECRET" | "$PY" "$ROOT/scripts/setup_config.py" save OPENAI_API_KEY
  else
    echo "  OpenAI: skipped; existing settings kept."
  fi
  SECRET=""

  echo "Optional: connect another AI service or a local model (OpenAI-compatible)."
  echo "  NVIDIA Nemotron: https://integrate.api.nvidia.com/v1   Local Ollama: http://localhost:11434/v1"
  DUME_URL=""
  printf '%s' "DumE endpoint URL (Enter to skip): "
  IFS= read -r DUME_URL || DUME_URL=""
  if [ -n "$DUME_URL" ]; then
    DUME_NAME=""
    printf '%s' "Model name (Enter for Nemotron on NVIDIA; required elsewhere): "
    IFS= read -r DUME_NAME || DUME_NAME=""
    ask_secret "DumE API key (hidden, Enter if none): "
    if ! printf '%s\n%s\n%s\n' "$DUME_URL" "$DUME_NAME" "$SECRET" | "$PY" "$ROOT/scripts/setup_config.py" save-dume; then
      echo "  DumE: not saved. Run ./setup.sh again to retry."
    fi
    SECRET=""
  else
    echo "  DumE: skipped; existing settings kept (offline if none)."
  fi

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

if [ "$INTERACTIVE" = 1 ] && command -v claude >/dev/null 2>&1; then
  LOGIN=""
  printf '%s' "Optional: sign in to Claude Code for background software builds? [y/N]: "
  IFS= read -r LOGIN || LOGIN=""
  case "$LOGIN" in
    y|Y|yes|YES|Yes)
      if ! claude auth login; then
        echo "  Claude Code sign-in did not finish. Run 'claude auth login' later."
      fi
      ;;
  esac
fi
echo "  Other providers: Anthropic, NVIDIA, OpenRouter and local Ollama. See MANUAL.md."

echo
echo "== 5/5  Verify the installation =="
CADRE_SETUP=1 "$ROOT/quickstart.sh" </dev/null
echo
echo "== Installed configuration =="
"$PY" "$ROOT/scripts/setup_config.py" verify

"$PY" - "$ROOT" "$TMP" <<'CLICHECK'
import json
import os
import subprocess
import sys
from pathlib import Path

root, tmp = Path(sys.argv[1]), Path(sys.argv[2])
cli = root / "cadre"
if not cli.is_file() or not os.access(cli, os.X_OK):
    raise SystemExit("Cadre setup: ./cadre is missing or not executable. Restore it with: chmod +x cadre")

env = dict(os.environ)
env.update({
    "CADRE_PROVIDER": "offline",
    "CADRE_BUS_DIR": str(tmp / "cli-bus"),
    "CADRE_TRACE_FILE": str(tmp / "cli-traces.jsonl"),
    "PYTHONDONTWRITEBYTECODE": "1",
})

def check(*args, raw=False):
    command = [str(cli)] + ([] if raw else ["--json"]) + list(args)
    try:
        result = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                text=True, capture_output=True, timeout=60)
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}")
        return result.stdout if raw else json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Cadre setup: ./cadre {' '.join(args)} failed: {exc}")

check("--help", raw=True)
routed = check("route", "What is 17 * 23?")
result = check("run", "What is 17 * 23?")
if routed.get("tier") != 0 or result.get("status") != "done" or result.get("output") != "391":
    raise SystemExit("Cadre setup: ./cadre did not return the expected calculation result.")
chat = check("chat", "--provider", "offline", "Triage: nightly build failed")
if chat.get("status") != "done":
    raise SystemExit("Cadre setup: ./cadre offline chat check failed.")
check("plugins", "list")
check("trace", "stats")
check("trace", "replay")
check("sandbox", "check")
check("workflows", "run", "applications")
print("  PASS     Cadre command line: offline tasks, integrations, history and isolation check")
CLICHECK

echo
echo "== Models Cadre can use =="
"$PY" - "$ROOT" <<'DETECT'
import sys
sys.path.insert(0, sys.argv[1])
from cli.console import describe_backends
from runtime.providers import detect_backends
print("  " + describe_backends(detect_backends()))
DETECT

echo
cat <<'NEXT'
Cadre setup is complete.

Next steps:
  ./cadre                                Workflows, recent traces, then the task console
  ./cadre workflows run pr-review
  ./cadre run "What is 17 * 23?"
  ./cadre chat --provider offline "Triage: the nightly build failed"
  ./cadre chat
  ./cadre --help

To connect an AI model, see MANUAL.md. Use ./cadre chat --provider offline
to stay offline even after connecting a model.
NEXT
