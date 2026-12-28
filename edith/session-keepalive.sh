#!/bin/bash
# Restart Edith's Claude Code session if it is not running. Cron runs this every 10 minutes and at boot.
# --continue picks up the last conversation, so a crash or a reboot does not lose the thread.
set -u
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
WORKSPACE="${CADRE_WORKSPACE:-$(cd "$(dirname "$0")/.." && pwd)}"
LOG="$HOME/.cache/cadre/session-keepalive.log"
mkdir -p "$(dirname "$LOG")"
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
up() { pgrep -f 'claude remote-control' >/dev/null 2>&1; }
start() {
  tmux kill-session -t edith 2>/dev/null
  tmux new-session -d -s edith -c "$WORKSPACE" "claude remote-control --name Edith $*"
  sleep 4
}

up && exit 0
log "session not running; starting"
start --continue
up || start            # nothing recorded recently: start a fresh session instead
if up; then log "started"; else log "start failed"; exit 1; fi
