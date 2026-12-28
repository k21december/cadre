"""Karen's kernel-level gate: rule-based default-deny check with origin taint tracking
before anything leaves the system (emails, git pushes, spending, deletion, publishing,
tool side-effects, or risky instructions to Jarvis).

Rules come from rules.json (start from rules.example.json); no AI, no LLM calls.
Origin taint tracking ensures tasks originating from untrusted/external sources
(web, email, x, webhook, external) can NEVER execute side-effect actions even if
prompt injection tries to bypass the rules.

karen_gate(action, task_id=None) -> {"decision": "approve"|"block"|"ask", "why": str}
decide_v2(action, r=None, origin=None, tracer=None) -> (decision, why)
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

TRUSTED_ORIGINS = frozenset({"user", "owner", "cli"})
TAINTED_ORIGINS = frozenset({"web", "email", "external", "x", "rss", "webhook", "untrusted"})
SIDE_EFFECT_ACTIONS = frozenset({
    "email",
    "spend",
    "delete",
    "publish",
    "push",
    "shell_write",
    "network_write",
    "trade",
})
READ_ONLY_ACTIONS = frozenset({"read", "work", "search", "inspect", "compute"})


def is_tainted(origin: str | None) -> bool:
    """Default-deny taint check: anything not explicitly in TRUSTED_ORIGINS is tainted."""
    if not origin or not isinstance(origin, str):
        return True
    return origin.strip().lower() not in TRUSTED_ORIGINS


def propagate_taint(parent_origin: str, child_origin: str = "user") -> str:
    """Once a task touches an untrusted origin, every downstream task inherits taint."""
    if is_tainted(parent_origin):
        return parent_origin.strip().lower() if parent_origin else "external"
    if is_tainted(child_origin):
        return child_origin.strip().lower() if child_origin else "external"
    return child_origin.strip().lower()


def rules():
    own = os.environ.get("KAREN_RULES", os.path.join(HERE, "rules.json"))
    with open(own if os.path.exists(own) else os.path.join(HERE, "rules.example.json")) as f:
        return json.load(f)


def decide(a, r=None):
    """Legacy v1 rule check + optional origin taint enforcement when 'origin' is supplied."""
    r, k = r or rules(), a.get("kind")

    # If an explicit origin is attached to the action, enforce taint tracking immediately.
    if "origin" in a and a["origin"] is not None:
        origin = str(a["origin"])
        if is_tainted(origin):
            if k in SIDE_EFFECT_ACTIONS or bool(a.get("side_effect")):
                return (
                    "block",
                    f"tainted origin '{origin}' cannot execute side-effect action '{k}' (prompt-injection defense)",
                )
            if k == "jarvis" and re.search(
                r"\b(" + "|".join(r["jarvis_risky_words"]) + r")\b", a.get("text", ""), re.I
            ):
                return (
                    "block",
                    f"tainted origin '{origin}' cannot trigger risky Jarvis instruction",
                )

    hit = next((b for b in r["never_contact"] if b.lower() in str(a.get("to", "")).lower()), None)
    if hit:
        return "block", f"the rules say never contact {hit}"
    if k == "email":
        e = r["email"]
        try:
            t = datetime.fromisoformat(a["local_time"])
        except (KeyError, ValueError):
            return "ask", "no recipient local time"
        if e.get("not_before") and t.date() < date.fromisoformat(e["not_before"]):
            return "block", f"no emails before {e['not_before']}"
        start, end = e["hours"]
        if DAYS[t.weekday()] not in e["days"] or not start <= t.hour < end:
            return "block", f"outside the send window ({t:%a %H:%M} recipient time)"
        if int(a.get("sent_today", 0)) >= e["daily_cap"]:
            return "block", f"{e['daily_cap']} emails already sent today"
        return "approve", "inside the send window and under the daily cap"
    if k == "jarvis":     # words that trade, move money or change a bot need the owner's OK; questions don't
        if re.search(r"\b(" + "|".join(r["jarvis_risky_words"]) + r")\b", a.get("text", ""), re.I):
            return "ask", "this could move money or change a bot setting"
        return "approve", "read-only question/report"
    if k == "spend":
        amt, cap = float(a.get("usd", 0)), float(a.get("cap", r["spend_cap_usd"]))
        return ("approve", f"${amt:.2f} within the ${cap:g} cap") if amt <= cap else ("ask", f"${amt:.2f} is over the ${cap:g} cap")
    if k == "push":
        return ("approve", "secret scan: 0 leaks") if a.get("leaks", 1) == 0 else ("block", "secret scan not clean")
    if k in READ_ONLY_ACTIONS and not a.get("side_effect"):
        return "approve", f"read-only action '{k}'"
    return "ask", f"no rule for '{k}'"


def decide_v2(
    action: dict[str, Any],
    r: dict[str, Any] | None = None,
    origin: str | None = None,
    tracer: Any = None,
) -> tuple[str, str]:
    """Kernel-level v2 gate: always enforces explicit origin taint + default-deny + OTel span."""
    effective_origin = origin if origin is not None else action.get("origin") or "external"
    enriched = {**action, "origin": effective_origin}
    tainted = is_tainted(effective_origin)
    kind = enriched.get("kind")

    if tainted and kind not in READ_ONLY_ACTIONS and not (kind == "jarvis"):
        # Default-deny: any unknown or side-effect action from a tainted origin is blocked.
        decision = "block"
        why = f"tainted origin '{effective_origin}' blocked from action '{kind}' (default-deny)"
    else:
        decision, why = decide(enriched, r=r)
        if tainted and decision == "ask":
            # Never nag the owner with prompt-injected approval requests from untrusted sources.
            decision = "block"
            why = f"tainted origin '{effective_origin}' cannot request approval for '{kind}': {why}"

    if tracer is not None:
        with tracer.span(
            "karen.gate",
            {
                "karen.decision": decision,
                "karen.why": why,
                "karen.origin": effective_origin,
                "karen.tainted": tainted,
                "karen.kind": str(kind),
                "karen.action": action,
            },
        ):
            pass

    return decision, why


def enforce_gate(
    action: dict[str, Any],
    origin: str = "external",
    task_id: str | None = None,
    tracer: Any = None,
) -> dict[str, Any]:
    """Run decide_v2, log to board if available, and return a structured gate result."""
    decision, why = decide_v2(action, origin=origin, tracer=tracer)
    try:
        import board
        label = action.get("to") or action.get("text", "")[:60] or action.get("kind")
        board.event(task_id, "karen", f"{decision} [{origin}] {action.get('kind')} {label}: {why}")
    except Exception:
        pass
    return {
        "decision": decision,
        "why": why,
        "origin": origin,
        "tainted": is_tainted(origin),
    }


def karen_gate(action, task_id=None):
    decision, why = decide(action)
    try:
        import board
        label = action.get("to") or action.get("text", "")[:60] or action.get("kind")
        board.event(task_id, "karen", f"{decision} {action.get('kind')} {label}: {why}")
    except Exception:
        pass  # the decision still stands even if the board can't be written
    return {"decision": decision, "why": why}


if __name__ == "__main__":     # python3 karen_gate.py '{"kind": "spend", "usd": 3}'   exit 0 only on approve
    out = karen_gate(json.loads(sys.argv[1]))
    print(json.dumps(out))
    sys.exit(0 if out["decision"] == "approve" else 1)
