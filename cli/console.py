"""The Task Bus Console: what a bare `./cadre` opens."""
from __future__ import annotations

import sys
from pathlib import Path

HELP = """Type a task and press Enter. Try:
  23 * 19                      answered by a script, 0 model tokens
  explain README.md            only as much of the file as needed is sent
Commands: /status  /stats  /help  /quit"""

TIERS = {0: "script", 1: "cheap model", 2: "Claude/Edith"}


def describe_backends(found: dict) -> str:
    cheap, claude = found.get("cheap"), found.get("claude")
    parts = [f"cheap model: {cheap.name} ({cheap.model})" if cheap else "cheap model: none",
             "Claude Code: signed in (no API key needed)" if claude else "Claude Code: not signed in"]
    if not cheap and not claude:
        parts.append("open-ended questions get offline placeholder replies")
    return " | ".join(parts)


def receipt(res: dict, total_saved: int) -> str:
    label = "cache" if res.get("cache_hit") else TIERS.get(res["tier"], str(res["tier"]))
    escalated = " (escalated)" if res.get("escalated") else ""
    return (f"  tier {res['tier']} {label}{escalated} | used {res['tokens']} tok | "
            f"saved ~{res['tokens_saved']} tok | session saved ~{total_saved} tok | {res['status']}")


def run_console(bus, execute, found: dict, stream=None) -> int:
    """`execute(goal)` returns a pipeline result; every task is recorded on the bus."""
    stream = stream or sys.stdin
    print("Cadre Task Bus Console")
    print(describe_backends(found))
    print(HELP)
    total_used = total_saved = count = 0
    while True:
        print("task> ", end="", flush=True)
        try:
            raw = stream.readline()
        except (KeyboardInterrupt, OSError):  # unreadable stdin is end of input
            raw = ""
        line = raw.strip()
        if not raw or line in ("/quit", "/exit", "quit", "exit"):
            print(f"\n{count} tasks | used {total_used} tok | saved ~{total_saved} tok (estimate)")
            return 0
        if not line:
            continue
        if line == "/help":
            print(HELP)
        elif line == "/stats":
            print(f"{count} tasks | used {total_used} tok | saved ~{total_saved} tok (estimate)")
        elif line == "/status":
            for t in bus.state()[-10:]:
                print(f"  {t['id']} [{t['worker']}] {t['status']}: {t['goal'][:80]}")
        elif line.startswith("/"):
            print("Unknown command. Try /help")
        else:
            task = None
            try:
                task = bus.add("dume", line)
                bus.event(task, "running")
                res = execute(line)
            except (OSError, ValueError, KeyboardInterrupt) as exc:
                why = str(exc) or type(exc).__name__
                if task:
                    bus.event(task, "failed", why=why)
                print(f"  failed: {why}")
                continue
            count += 1
            total_used += res["tokens"]
            total_saved += res["tokens_saved"]
            bus.event(task, res["status"], result=res["output"], tier=res["tier"], tokens_used=res["tokens"],
                      tokens_saved=res["tokens_saved"], cache_hit=res["cache_hit"], escalated=res["escalated"])
            print(res["output"])
            print(receipt(res, total_saved))
