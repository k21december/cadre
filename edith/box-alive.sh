#!/bin/bash
# Heartbeat, once a minute from cron: stamps the log at :00 and :30. Some hosts pause an idle VM without a reboot,
# so a gap over 75 s means the box was asleep. On a gap: log how long, then run the keepalive to restore everything.
C="$HOME/.cache/cadre"; A="$C/box-alive.log"
mkdir -p "$C"
stamp() {
  local now last gap
  now=$(date +%s)
  last=$(tail -1 "$A" 2>/dev/null | cut -d' ' -f1)
  echo "$now $(date '+%F %T %Z')" >> "$A"
  [ -n "$last" ] || return
  gap=$((now - last))
  if [ "$gap" -gt 75 ]; then
    echo "$(date '+%F %T %Z') GAP ${gap}s: paused $(date -d @"$last" '+%T'), resumed $(date -d @"$now" '+%T')" >> "$C/box-alive-gaps.log"
    touch "$C/wake-pending"
    setsid nohup "$(dirname "$0")/services-keepalive.sh" >/dev/null 2>&1 < /dev/null &
  fi
}
stamp
sleep 30
stamp
[ "$(wc -l < "$A")" -gt 20000 ] && tail -5000 "$A" > "$A.tmp" && mv "$A.tmp" "$A"
exit 0
