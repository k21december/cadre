#!/bin/bash
# Block git push when the commits being pushed look like they contain a secret.
# Prints no secret values. shortcut: a few key patterns only, so run gitleaks too before a repo goes public.
input=$(cat)
cmd=$(printf '%s' "$input" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    d={}
print((d.get("tool_input") or {}).get("command") or "")')
case "$cmd" in
  *"git push"*) ;;
  *) exit 0 ;;
esac
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
# Scan the working tree diff plus commits not on the upstream, if any.
blob=$(
  git diff HEAD 2>/dev/null
  git diff --cached 2>/dev/null
  if git rev-parse --abbrev-ref '@{upstream}' >/dev/null 2>&1; then
    git diff '@{upstream}...HEAD' 2>/dev/null
  else
    git log -p --all -n 20 2>/dev/null
  fi
)
if printf '%s' "$blob" | grep -E -q 'BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|xox[baprs]-|AIza[0-9A-Za-z_-]{20,}'; then
  echo "Secret scan blocked this git push: the outgoing changes look like they contain a key or token." >&2
  exit 2
fi
exit 0
