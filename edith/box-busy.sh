#!/bin/bash
# Once a minute from cron: while a job is running, make a little real activity so an idle-pausing host sees none.
# It does nothing when no job runs. BUSY_PATTERN is what counts as a job.
if pgrep -f -- "${BUSY_PATTERN:-claude -p|pipeline\.py _run|cami\.computer}" >/dev/null; then
  curl -s -m 5 -o /dev/null "http://127.0.0.1:${CAMI_CDP_PORT:-9222}/json/version"
  mkdir -p "$HOME/.cache/cadre" && date +%s > "$HOME/.cache/cadre/box-busy.last"
fi
exit 0
