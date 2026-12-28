"""Offline tests for Cadre v2 Deterministic-First 3-Tier Router."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.router import (
    TIER_0_DETERMINISTIC,
    TIER_1_DUME,
    TIER_2_EDITH,
    execute_tier0,
    route,
)
from telemetry.otel import Tracer, load_spans


def test_tier0_deterministic_routes_and_executes_zero_tokens(tmp_path):
    (tmp_path / "alpha.py").write_text("print(1)", encoding="utf-8")
    tracer = Tracer(trace_file=tmp_path / "traces.jsonl", enable_otel_sdk=False)

    d_math = route("What is 17 * 23?", tracer=tracer)
    assert d_math.tier == TIER_0_DETERMINISTIC
    assert d_math.worker == "deterministic"
    assert d_math.estimated_tokens == 0
    assert d_math.estimated_cost_usd == 0.0
    assert execute_tier0(d_math, "What is 17 * 23?", workdir=tmp_path, tracer=tracer) == "391"

    d_json = route('validate json: {"ok": true}', tracer=tracer)
    assert d_json.tier == TIER_0_DETERMINISTIC
    assert "valid JSON" in execute_tier0(d_json, 'validate json: {"ok": true}', workdir=tmp_path)

    d_wc = route("word count: one two three four", tracer=tracer)
    assert d_wc.tier == TIER_0_DETERMINISTIC
    wc = json.loads(execute_tier0(d_wc, "word count: one two three four", workdir=tmp_path))
    assert wc["words"] == 4

    d_ls = route("list files", tracer=tracer)
    assert d_ls.tier == TIER_0_DETERMINISTIC
    assert "alpha.py" in execute_tier0(d_ls, "list files", workdir=tmp_path)

    spans = load_spans(tmp_path / "traces.jsonl")
    assert any(s["name"] == "router.route" and s["attributes"]["router.tier"] == 0 for s in spans)
    assert any(s["name"] == "tier0.exec" for s in spans)


def test_tier1_dume_for_triage_and_classification():
    dec = route("Triage and classify this support ticket: nightly build failed", origin="email")
    assert dec.tier == TIER_1_DUME
    assert dec.worker == "dume"
    assert dec.tainted is True
    assert dec.origin == "email"


def test_tier2_edith_for_complex_engineering():
    dec = route("Architect and build a multi-file webhook service with integration tests", origin="user")
    assert dec.tier == TIER_2_EDITH
    assert dec.worker == "edith"
    assert dec.tainted is False
    assert dec.estimated_tokens > 0
