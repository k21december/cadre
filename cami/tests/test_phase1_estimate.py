import os

import pytest

from cami.estimate import estimate, estimate_text, parse_request
from cami.style import lint_say

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "estimate")
STATS = os.path.join(FIX, "stats.csv")
USAGE = os.path.join(FIX, "usage.jsonl")
AIRPLANE = "how much would running the airplane build with 4 parallel agents cost, and would it go over?"


# Fixture per-phase totals: alpha1=1, alpha2=2+1=3, beta1=2, beta2=4, beta3=5 -> p25=2, p75=4.
# Phases per project: 2 and 3 -> median 2.5 -> 3. Retry row (1.0) is cheaper than first tries -> overhead 0.
def test_build_default_phases_exact():
    r = estimate("build", stats_path=STATS, usage_path=USAGE)
    assert (r["low"], r["high"]) == (6, 12)
    assert r["basis"] == "3 phases from 6 runs"  # header-like and n/a rows skipped
    assert r["over_cap"] is False and r["cap"] == 35.0
    assert lint_say(r["say"]) == []


def test_explicit_phases_and_agents_exact():
    r = estimate("build", phases=2, parallel_agents=3, cap=20, stats_path=STATS, usage_path=USAGE)
    assert (r["low"], r["high"]) == (12, 24)
    assert r["over_cap"] is True
    assert "go over your $20 cap" in r["say"]
    assert lint_say(r["say"]) == []


def test_overhead_from_retries(tmp_path):
    # First try 2.0, retry 3.0 -> overhead 0.5; one phase total 5.0; 2 agents -> 5 * (2 + 0.5) = 12.5.
    p = tmp_path / "s.csv"
    p.write_text("date,project,phase,engine,outcome,cost,attempts\n"
                 "d,x,Phase 1: a,claude,check-failed,2.0,1\n"
                 "d,x,Phase 1: a,claude,done,3.0,2\n")
    r = estimate("build", phases=1, parallel_agents=2, stats_path=str(p), usage_path=USAGE)
    assert (r["low"], r["high"]) == (12, 13)


def test_task_uses_usage_not_phases():
    # usage p25-p75 = 0.2-0.4 -> $0-$1; phase rows would give $2-$4.
    r = estimate("task", stats_path=STATS, usage_path=USAGE)
    assert (r["low"], r["high"]) == (0, 1)
    assert r["basis"] == "1 task from 5 runs"
    r2 = estimate_text("how much to research X", stats_path=STATS, usage_path=USAGE)
    assert r2 == r


@pytest.mark.parametrize("text,expected", [
    (AIRPLANE, ("build", None, 4)),
    ("a 3 phases build", ("build", 3, 1)),
    ("how much to research X", ("task", None, 1)),
    ("draft a report with two parallel agents", ("task", None, 2)),
    ("research a 4 phases pipeline project", ("build", 4, 1)),
    ("cost of the rover build", ("build", None, 1)),
])
def test_parse_request(text, expected):
    assert parse_request(text) == expected


def test_no_logs_never_invents_a_price(tmp_path):
    for kind in ("build", "task"):
        r = estimate(kind, stats_path=tmp_path / "none.csv", usage_path=tmp_path / "none.jsonl")
        assert r["over_cap"] and r["basis"] == "no past runs yet" and "$" not in r["say"]
        assert lint_say(r["say"]) == []
