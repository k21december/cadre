"""Cost estimates from real past runs (no AI, stdlib only).

Data:
  .stats.csv   one row per pipeline phase attempt: project, phase, outcome, cost, attempts.
  usage.jsonl  one JSON per claude run, with cost_usd.

Build math:
  1. Per-phase total = sum of cost over every row (attempt) with the same project + phase.
     The phase key is its number ("Phase 2: ..." -> 2); titles without a number key on the title.
  2. low/high = 25th/75th percentile of those per-phase totals across all projects.
  3. Times the phase count (explicit, or the median number of phases per project in the logs).
  4. Times the parallel factor.

Parallel factor: "N parallel agents" means N agents each running the phase list, so the
work is N times one pipeline, plus coordination (merging, conflicts, re-runs) for every
extra agent. We price that coordination like a re-attempt, from the data:
  overhead = mean cost of retry rows (attempts > 1) / mean cost of first-attempt rows - 1,
  clamped to [0, 1]
  factor   = N + overhead * (N - 1)        (N=1 -> 1, no overhead for a single agent)
In the real logs retry rows are cheaper than first attempts, so overhead clamps to 0 and
the factor is just N; retry spend is already inside the per-phase totals of step 1.

Task math: a single runner task (research, draft, ...) is one claude run, so it is
priced as the 25th-75th percentile of cost_usd in usage.jsonl, not from phase rows.
"""
import csv
import json
import math
import os
import re
import statistics

from cami import PROJECTS, RUNTIME
from cami.style import lint_say

STATS_PATH = PROJECTS / ".stats.csv"      # written by edith/pipeline.py
USAGE_PATH = RUNTIME / "usage.jsonl"      # written by cami/runner.py

_NUM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
              "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_N = r"(\d+|" + "|".join(_NUM_WORDS) + r")"
_TASK_WORDS = re.compile(r"\b(research|draft|debug|teach|explain|write|summarize|look up)\b", re.I)
_BUILD_WORDS = re.compile(r"\b(build|pipeline project)\b", re.I)


def _num(word):
    return int(word) if word.isdigit() else _NUM_WORDS[word.lower()]


def parse_request(text):
    """Return (project_kind, phases, parallel_agents) from free text."""
    phases_m = re.search(_N + r"\s+phases?\b", text, re.I)
    agents_m = re.search(_N + r"\s+(?:parallel\s+)?agents?\b", text, re.I)
    phases = _num(phases_m.group(1)) if phases_m else None
    agents = _num(agents_m.group(1)) if agents_m else 1
    if phases is not None or _BUILD_WORDS.search(text) or not _TASK_WORDS.search(text):
        kind = "build"
    else:
        kind = "task"
    return kind, phases, agents


def _load_phase_totals(stats_path):
    """{(project, phase_key): total_cost}, parallel overhead, number of rows used."""
    totals, first, retry = {}, [], []
    with open(stats_path, newline="") as f:
        for r in csv.DictReader(f):
            project, phase = (r.get("project") or "").strip(), (r.get("phase") or "").strip()
            if not project or not phase or project == "project":  # junk or repeated header
                continue
            try:
                cost = float(r["cost"])
            except (TypeError, ValueError):
                continue
            m = re.match(r"Phase\s+(\d+)", phase)
            key = (project, int(m.group(1)) if m else phase)
            totals[key] = totals.get(key, 0.0) + cost
            (first if (r.get("attempts") or "1").strip() == "1" else retry).append(cost)
    overhead = 0.0
    if first and retry and statistics.mean(first) > 0:
        overhead = min(1.0, max(0.0, statistics.mean(retry) / statistics.mean(first) - 1))
    return totals, round(overhead, 4), len(first) + len(retry)


def _load_usage_costs(usage_path):
    costs = []
    with open(usage_path) as f:
        for line in f:
            try:
                costs.append(float(json.loads(line)["cost_usd"]))
            except (ValueError, KeyError, TypeError):
                continue
    return costs


def _quartiles(values):
    if len(values) < 2:
        return values[0], values[0]
    q = statistics.quantiles(values, n=4, method="inclusive")
    return round(q[0], 4), round(q[2], 4)


def median_phases(totals):
    per_project = {}
    for project, _ in totals:
        per_project[project] = per_project.get(project, 0) + 1
    return math.ceil(statistics.median(per_project.values()))


def estimate(project_kind, phases=None, parallel_agents=1, cap=35.0,
             stats_path=STATS_PATH, usage_path=USAGE_PATH):
    agents = max(1, int(parallel_agents))
    source = usage_path if project_kind == "task" else stats_path
    if not os.path.exists(source):   # a new install has no run logs; never invent a price
        return {"low": 0, "high": math.ceil(cap), "cap": float(cap), "over_cap": True, "basis": "no past runs yet",
                "say": "I don't have any past runs to price that from yet, so I would check with you first."}
    if project_kind == "task":
        costs = _load_usage_costs(usage_path)
        lo, hi = _quartiles(costs)
        lo, hi = lo * agents, hi * agents
        basis = f"1 task from {len(costs)} runs"
    else:
        totals, overhead, used = _load_phase_totals(stats_path)
        count = phases or median_phases(totals)
        p25, p75 = _quartiles(list(totals.values()))
        factor = agents + overhead * (agents - 1)
        lo, hi = round(p25 * count * factor, 4), round(p75 * count * factor, 4)
        basis = f"{count} phases from {used} runs"
    low, high = math.floor(lo), math.ceil(hi)
    if high <= low:
        high = low + 1
    over = high > cap
    cap_txt = f"${cap:g}"
    rng = f"Under ${high}" if low == 0 else f"About ${low} to ${high}"
    if over:
        say = f"{rng}, which would go over your {cap_txt} cap, so I would check with you first."
    else:
        say = f"{rng}, which fits under your {cap_txt} cap."
    assert not lint_say(say), lint_say(say)
    return {"low": low, "high": high, "cap": float(cap), "over_cap": over, "basis": basis, "say": say}


def estimate_text(text, cap=35.0, **paths):
    kind, phases, agents = parse_request(text)
    return estimate(kind, phases, agents, cap=cap, **paths)
