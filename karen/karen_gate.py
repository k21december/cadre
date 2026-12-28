"""Karen's gate: one rule-based check before anything leaves the system (emails, git pushes, spending, every
instruction to Jarvis). Rules come from rules.json (start from rules.example.json); no AI. Reads never come here.

karen_gate(action, task_id=None) -> {"decision": "approve"|"block"|"ask", "why": str}
Each decision is logged as a board event (who: karen).
"""
import json
import os
import re
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def rules():
    own = os.environ.get("KAREN_RULES", os.path.join(HERE, "rules.json"))
    with open(own if os.path.exists(own) else os.path.join(HERE, "rules.example.json")) as f:
        return json.load(f)


def decide(a, r=None):
    r, k = r or rules(), a.get("kind")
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
    return "ask", f"no rule for '{k}'"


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
