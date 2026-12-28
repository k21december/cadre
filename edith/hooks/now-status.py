#!/usr/bin/env python3
"""PostToolUse/Stop hook: shows Edith's current step in Karen's current-status file (karen/now.py). Always exits 0, prints nothing."""
import json, os, re, sys

try:
    d = json.load(sys.stdin)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "karen"))
    from now import put
    agent = os.environ.get("NOW_AGENT") or "edith"
    if d.get("hook_event_name") == "Stop":
        put(agent, "Finished the last task, waiting for the next message", "idle")
    else:
        i, tool = d.get("tool_input") or {}, str(d.get("tool_name", ""))
        # only the human description or a file name: never the command, the output or file contents
        step = i.get("description") or (f"{'Reading' if tool == 'Read' else 'Editing'} {os.path.basename(i['file_path'])}" if i.get("file_path")
                                        else "Using " + tool.split("__")[-1].replace("_", " "))
        step = re.sub(r"(?i)\b(password|passwd|token|secret|api[ _-]?key|bearer)\b\s*[:=]?\s*\S*\d\S*|\b[\w+/=-]{28,}", "[hidden]", str(step))
        put(agent, (("helper: " if d.get("agent_id") else "") + step)[:120])
except Exception:
    pass
