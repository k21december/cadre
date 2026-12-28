"""Karen's answer verifier: deterministic checks that decide whether to escalate.

It cannot prove an answer is right. It catches answers that are visibly unusable,
so the expensive model is only paid for when the cheap one failed.
"""
from __future__ import annotations

import ast
import json
import re

_UNSURE = re.compile(
    r"\b(i\s+(am|'m)\s+(not\s+(sure|certain|able)|unable)|i\s+(do\s+not|don't)\s+know|i\s+(cannot|can't)\s+"
    r"(help|determine|answer|complete|access)|as\s+an\s+ai)\b|\bESCALATE\b", re.I)
_WANTS_JSON = re.compile(r"\b(as|in|return|reply with|output)\s+(valid\s+)?json\b", re.I)
_FENCE = re.compile(r"```(python|py|json)\n(.*?)```", re.S | re.I)


def verify_output(goal: str, output: str, *, status: str = "done", finish_reason: str = "stop") -> tuple[bool, str]:
    """Return (passed, reason)."""
    text = (output or "").strip()
    if status == "max-steps":
        return False, "the worker ran out of steps"
    if not text:
        return False, "empty answer"
    if finish_reason in ("length", "max_tokens"):
        return False, "answer was cut off"
    if _UNSURE.search(text[:400]):
        return False, "the worker said it could not answer"
    if _WANTS_JSON.search(goal):
        body = re.sub(r"^```(json)?|```$", "", text, flags=re.M).strip()
        try:
            json.loads(body)
        except ValueError:
            return False, "JSON was requested but the answer is not valid JSON"
    for lang, code in _FENCE.findall(text):
        try:
            json.loads(code) if lang.lower() == "json" else ast.parse(code)
        except (SyntaxError, ValueError):
            return False, f"the {lang} block does not parse"
    return True, "passed deterministic checks"
