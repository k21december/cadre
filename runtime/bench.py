"""Token benchmark: Cadre's pipeline against a naive client, on the same tasks.

Both sides are measured the same way (characters / 4 of what is actually handed
to the model), using a stand-in model, so it is free, offline and repeatable.
The naive client makes one call per task with every tool schema and every named
file in full. It does not measure Claude Code itself or answer quality.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from runtime.direct_agent import COMPACT_SYSTEM_PROMPT, default_tools
from runtime.pipeline import estimate_prompt_tokens, run_task
from runtime.providers import LLMResponse, Provider, TokenUsage
from runtime.tokenomics import Cache, est_tokens, referenced_files
from telemetry.otel import Tracer

TASKS = [
    "What is 17 * 23?",
    "word count: the quick brown fox jumps over the lazy dog",
    'validate json: {"a": [1, 2, 3]}',
    "explain the function handler_42 in service.py",
    "explain the function handler_42 in service.py",
    "summarize the failure in build.log",
    "Label this: the nightly backup finished",
    "Label this: the nightly backup finished",
]


class _Meter(Provider):
    name, model = "meter", "meter"

    def __init__(self):
        self.sent = 0

    def chat(self, messages, tools=None, temperature=0.2, max_tokens=1024):
        prompt = estimate_prompt_tokens(messages, tools)
        reply = "It validates the input, then returns the result."
        self.sent += prompt + est_tokens(reply)
        return LLMResponse(content=reply, model=self.model, provider=self.name,
                           usage=TokenUsage(prompt_tokens=prompt, completion_tokens=est_tokens(reply)))


def _fixtures(root: Path) -> None:
    (root / "service.py").write_text("".join(
        f"def handler_{i}(value):\n    checked = int(value) + {i}\n    return checked\n\n\n" for i in range(120)))
    (root / "build.log").write_text("".join(
        f"2026-01-01 step {i} ok: compiled module {i}\n" for i in range(600))
        + "ERROR: linker failed: missing symbol foo\n" + "cleanup done\n" * 50)


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        _fixtures(root)
        schemas = default_tools(root).schemas()
        naive_meter, meter, rows = _Meter(), _Meter(), []
        cache = Cache(root / ".cadre" / "cache")
        for goal in TASKS:
            full = "\n".join([goal] + [p.read_text() for p in referenced_files(goal, root)])
            before = naive_meter.sent
            naive_meter.chat([{"role": "system", "content": COMPACT_SYSTEM_PROMPT},
                              {"role": "user", "content": full}], tools=schemas)
            start = meter.sent
            res = run_task(goal, provider=meter, workspace=root, cache=cache,
                           tracer=Tracer(trace_file=root / "trace.jsonl"))
            rows.append({"task": goal, "naive": naive_meter.sent - before, "cadre": meter.sent - start,
                         "tier": res["tier"], "cache_hit": res["cache_hit"]})
    naive, cadre = sum(r["naive"] for r in rows), sum(r["cadre"] for r in rows)
    return {"rows": rows, "naive_tokens": naive, "cadre_tokens": cadre,
            "saved_percent": round(100 * (naive - cadre) / naive, 1)}


def format_report(report: dict) -> str:
    lines = [f"{'naive':>8} {'cadre':>8}  path    task"]
    for r in report["rows"]:
        path = "cache" if r["cache_hit"] else ("script" if r["tier"] == 0 else f"tier {r['tier']}")
        lines.append(f"{r['naive']:>8} {r['cadre']:>8}  {path:<7} {r['task']}")
    lines.append(f"{report['naive_tokens']:>8} {report['cadre_tokens']:>8}  total: "
                 f"{report['saved_percent']}% fewer tokens (estimated at 4 chars/token)")
    return "\n".join(lines)
