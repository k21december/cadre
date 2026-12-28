#!/bin/bash
# Keep the services in services.conf running. Cron runs this every 5 minutes and at boot; it is safe to run by hand.
# After the box was paused or rebooted it sends one push: "Box back up, 3/3 services running".
set -u
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
HERE="$(cd "$(dirname "$0")" && pwd)"
CONF="${CADRE_SERVICES_CONF:-$HERE/services.conf}"
C="$HOME/.cache/cadre"
mkdir -p "$C"
log() { echo "$(date '+%F %T') $*" >> "$C/services-keepalive.log"; }
[ -f "$CONF" ] || { log "no $CONF; copy services.example.conf"; exit 1; }
exec 8>"$C/services-keepalive.lock"
flock -n 8 || exit 0                       # one run at a time
cd "$HERE/.." || exit 1

# Cron only fires while the box is awake, so a gap over 8 minutes since the last run means it slept.
now=$(date +%s); last=$(cat "$C/services-keepalive.last" 2>/dev/null || echo "$now")
echo "$now" > "$C/services-keepalive.last"
woke=0
if [ $((now - last)) -gt 480 ] || [ -e "$C/wake-pending" ]; then woke=1; log "the box was paused; restoring everything"; fi

up=0; total=0
while IFS='|' read -r name check start; do
  name="$(echo "$name" | xargs)"
  case "$name" in ''|'#'*) continue ;; esac
  total=$((total + 1))
  if ! bash -c "$check" >/dev/null 2>&1 < /dev/null; then
    log "$name is not running; starting"
    bash -c "$start" >/dev/null 2>&1 < /dev/null 8>&-
    sleep "${START_WAIT:-4}"
    bash -c "$check" >/dev/null 2>&1 < /dev/null || { log "ERROR $name failed to start"; continue; }
    log "$name started"
  fi
  up=$((up + 1))
done < "$CONF"

echo "$up/$total services running"
if [ "$woke" = 1 ]; then
  rm -f "$C/wake-pending"
  [ -n "${NTFY_TOPIC:-}" ] && curl -s -m 10 -H "Title: Box back up" -d "Box back up, $up/$total services running." \
    "${NTFY_BASE:-https://ntfy.sh}/$NTFY_TOPIC" >/dev/null
  log "back up, $up/$total services"
fi
[ "$up" = "$total" ]
