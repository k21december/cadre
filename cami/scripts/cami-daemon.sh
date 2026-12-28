#!/bin/bash
# Start/stop/status for Cami's always-on listener. Works under cron's empty env (absolute paths only).
# Boot it with this crontab line (documented, not installed):
#   @reboot /path/to/cadre/cami/scripts/cami-daemon.sh start
# Optional data/runtime/daemon.env (KEY=VALUE lines, e.g. CAMI_NTFY_BASE) is loaded first, since cron passes no env.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$ROOT/data/runtime/daemon.env" ] && { set -a; . "$ROOT/data/runtime/daemon.env"; set +a; }
RT="${CAMI_RUNTIME_DIR:-$ROOT/data/runtime}"
PIDF="$RT/daemon.pid"
LOGD="$RT/logs"
PY="$ROOT/.venv/bin/python"

alive() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }

case "${1:-}" in
  start)
    if alive; then echo "running (pid $(cat "$PIDF"))"; exit 0; fi
    mkdir -p "$LOGD"
    cd "$ROOT" || exit 1
    export CAMI_RUNTIME_DIR="$RT"
    setsid nohup "$PY" -m cami.daemon run >>"$LOGD/daemon.log" 2>&1 </dev/null &
    echo $! >"$PIDF"   # daemon rewrites it with its own pid once up; same pid since setsid execs in place here
    sleep 1
    if alive; then echo "started (pid $(cat "$PIDF"))"; else echo "failed to start, see $LOGD/daemon.log"; exit 1; fi
    ;;
  stop)
    if alive; then
      pid="$(cat "$PIDF")"
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid"
      for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
      kill -0 "$pid" 2>/dev/null && kill -KILL -- "-$pid" 2>/dev/null
    fi
    rm -f "$PIDF"
    echo "stopped"
    ;;
  status)
    if alive; then echo "running (pid $(cat "$PIDF"))"; exit 0; else echo "stopped"; exit 3; fi
    ;;
  *) echo "usage: $0 start|stop|status"; exit 2 ;;
esac
