"""Unified OpenTelemetry spine and offline deterministic trace replay for Cadre v2."""

from .otel import (
    Span,
    Tracer,
    analyze_traces,
    estimate_cost_usd,
    load_spans,
)
from .replay import (
    ReplayDiff,
    ReplayReport,
    TraceReplayer,
    replay_trace,
)

__all__ = [
    "Span",
    "Tracer",
    "analyze_traces",
    "estimate_cost_usd",
    "load_spans",
    "ReplayDiff",
    "ReplayReport",
    "TraceReplayer",
    "replay_trace",
]
