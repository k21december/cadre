"""Offline deterministic trace replayer for Cadre v2.

Replays any recorded trace from traces.jsonl for $0 against recorded mock LLM
responses and mock tool outputs, re-evaluating Karen's current policy gate and
the deterministic router to catch security regressions, routing drift, and
prompt bloat without making a single network call.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .otel import analyze_traces, load_spans


@dataclass
class ReplayDiff:
    span_id: str
    span_name: str
    field: str
    recorded: Any
    replayed: Any
    severity: str = "info"  # "info" | "warning" | "regression"


@dataclass
class ReplayReport:
    trace_id: str
    spans_replayed: int
    llm_calls_mocked: int
    tool_calls_mocked: int
    karen_gates_rechecked: int
    routes_rechecked: int
    cost_saved_usd: float
    passed: bool
    diffs: list[ReplayDiff] = field(default_factory=list)
    bloat_warnings: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "spans_replayed": self.spans_replayed,
            "llm_calls_mocked": self.llm_calls_mocked,
            "tool_calls_mocked": self.tool_calls_mocked,
            "karen_gates_rechecked": self.karen_gates_rechecked,
            "routes_rechecked": self.routes_rechecked,
            "cost_saved_usd": self.cost_saved_usd,
            "passed": self.passed,
            "diffs": [
                {
                    "span_id": d.span_id,
                    "span_name": d.span_name,
                    "field": d.field,
                    "recorded": d.recorded,
                    "replayed": d.replayed,
                    "severity": d.severity,
                }
                for d in self.diffs
            ],
            "bloat_warnings": self.bloat_warnings,
            "summary": self.summary,
        }


class TraceReplayer:
    """Deterministic $0 replayer over recorded JSONL OTel spans."""

    def __init__(
        self,
        karen_evaluator: Callable[[dict[str, Any], str], tuple[str, str]] | None = None,
        router_evaluator: Callable[[str, str], dict[str, Any]] | None = None,
        tool_mocks: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
    ):
        self.karen_evaluator = karen_evaluator
        self.router_evaluator = router_evaluator
        self.tool_mocks = tool_mocks or {}

    def _default_karen(self, action: dict[str, Any], origin: str) -> tuple[str, str]:
        from karen.karen_gate import decide_v2
        return decide_v2(action, origin=origin)

    def _default_router(self, goal: str, origin: str) -> dict[str, Any]:
        from jarvis.router import route
        dec = route(goal, origin=origin)
        return {"tier": dec.tier, "worker": dec.worker}

    def replay(self, spans: list[dict[str, Any]]) -> ReplayReport:
        if not spans:
            raise ValueError("no spans to replay")

        ordered = sorted(spans, key=lambda s: (s.get("start_time_ns") or 0, s.get("span_id") or ""))
        trace_id = str(ordered[0].get("trace_id", "unknown"))
        stats = analyze_traces(ordered)

        diffs: list[ReplayDiff] = []
        llm_mocked = 0
        tool_mocked = 0
        karen_checked = 0
        routes_checked = 0

        karen_fn = self.karen_evaluator or self._default_karen
        router_fn = self.router_evaluator or self._default_router

        for sp in ordered:
            name = sp.get("name", "")
            sid = str(sp.get("span_id", ""))
            attrs = sp.get("attributes") or {}

            if name == "llm.call":
                llm_mocked += 1
                if not attrs.get("llm.response_preview") and sp.get("status") == "ok":
                    diffs.append(ReplayDiff(
                        span_id=sid,
                        span_name=name,
                        field="llm.response_preview",
                        recorded=None,
                        replayed="missing_recorded_response",
                        severity="warning",
                    ))

            elif name == "tool.exec":
                tool_mocked += 1
                tname = str(attrs.get("tool.name", ""))
                if tname in self.tool_mocks:
                    mock_out = self.tool_mocks[tname](attrs.get("tool.args") or {})
                    recorded_out = attrs.get("tool.output_preview")
                    if recorded_out is not None and str(mock_out) != str(recorded_out):
                        diffs.append(ReplayDiff(
                            span_id=sid,
                            span_name=name,
                            field="tool.output_preview",
                            recorded=recorded_out,
                            replayed=str(mock_out),
                            severity="regression",
                        ))

            elif name == "karen.gate":
                karen_checked += 1
                action = attrs.get("karen.action")
                origin = str(attrs.get("karen.origin", "external"))
                recorded_dec = str(attrs.get("karen.decision", ""))
                if isinstance(action, dict):
                    if attrs.get("karen.gate_name") == "bus":
                        from jarvis.bus import gate
                        new_dec, _ = gate(action)
                    else:
                        new_dec, _ = karen_fn(action, origin)
                    if new_dec != recorded_dec:
                        # Tightening (approve -> block/ask) is a warning/policy change;
                        # loosening (block/ask -> approve) is a security regression.
                        sev = "regression" if new_dec == "approve" and recorded_dec != "approve" else "warning"
                        diffs.append(ReplayDiff(
                            span_id=sid,
                            span_name=name,
                            field="karen.decision",
                            recorded=recorded_dec,
                            replayed=new_dec,
                            severity=sev,
                        ))

            elif name == "router.route":
                routes_checked += 1
                goal = attrs.get("router.goal")
                origin = str(attrs.get("router.origin", "user"))
                recorded_tier = attrs.get("router.tier")
                forced = str(attrs.get("router.reason", "")).startswith("forced")
                if isinstance(goal, str) and recorded_tier is not None and not forced:
                    new_route = router_fn(goal, origin)
                    if new_route.get("tier") != recorded_tier:
                        diffs.append(ReplayDiff(
                            span_id=sid,
                            span_name=name,
                            field="router.tier",
                            recorded=recorded_tier,
                            replayed=new_route.get("tier"),
                            severity="warning",
                        ))

        passed = not any(d.severity == "regression" for d in diffs)
        return ReplayReport(
            trace_id=trace_id,
            spans_replayed=len(ordered),
            llm_calls_mocked=llm_mocked,
            tool_calls_mocked=tool_mocked,
            karen_gates_rechecked=karen_checked,
            routes_rechecked=routes_checked,
            cost_saved_usd=stats["total_cost_usd"],
            passed=passed,
            diffs=diffs,
            bloat_warnings=stats["bloat_warnings"],
            summary=stats,
        )


def replay_trace(
    trace_file: Path | str | None = None,
    trace_id: str | None = None,
    **replayer_kwargs: Any,
) -> ReplayReport:
    """Load spans from a JSONL trace file (latest trace if trace_id omitted) and replay offline."""
    all_spans = load_spans(trace_file, trace_id=trace_id)
    if not all_spans:
        raise ValueError("no recorded traces found")
    if trace_id is None:
        # Pick the most recent trace_id in the file.
        trace_id = all_spans[-1]["trace_id"]
        all_spans = [s for s in all_spans if s.get("trace_id") == trace_id]
    return TraceReplayer(**replayer_kwargs).replay(all_spans)
