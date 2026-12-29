"""Unified OpenTelemetry-compatible tracer for Cadre v2.

Instruments every stage of the pipeline with a single trace_id:
  frontend -> router.route -> bus.dispatch -> llm.call -> tool.exec -> karen.gate -> sandbox.exec

Zero hard dependencies: exports W3C-formatted spans directly to JSONL (.cadre/traces.jsonl)
and optionally mirrors them to the OpenTelemetry Python SDK if installed and configured.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent

# Approximate USD per 1M tokens (input, output, cached_input).
# Free/local endpoints are $0.00.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float, float]] = {
    "nvidia/nemotron": (0.0, 0.0, 0.0),
    "nemotron": (0.0, 0.0, 0.0),
    "ollama/": (0.0, 0.0, 0.0),
    "offline": (0.0, 0.0, 0.0),
    "mock": (0.0, 0.0, 0.0),
    "gpt-4o-mini": (0.15, 0.60, 0.075),
    "gpt-4o": (2.50, 10.00, 1.25),
    "o3-mini": (1.10, 4.40, 0.55),
    "claude-3-5-haiku": (0.80, 4.00, 0.08),
    "claude-haiku-4": (0.80, 4.00, 0.08),
    "claude-3-5-sonnet": (3.00, 15.00, 0.30),
    "claude-sonnet-4": (3.00, 15.00, 0.30),
    "claude-opus-4": (15.00, 75.00, 1.50),
}

BLOAT_PROMPT_TOKEN_THRESHOLD = 4000
BLOAT_RATIO_THRESHOLD = 20.0


def estimate_cost_usd(
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cached_tokens: int = 0,
) -> float:
    """Estimate USD cost for a single LLM call based on model prefix matching."""
    m = (model or "").lower()
    rates = (0.0, 0.0, 0.0)
    for prefix, pricing in MODEL_PRICING_PER_1M.items():
        if prefix in m:
            rates = pricing
            break
    billable_prompt = max(0, int(prompt_tokens) - int(cached_tokens))
    cost = (
        (billable_prompt / 1_000_000) * rates[0]
        + (int(completion_tokens) / 1_000_000) * rates[1]
        + (int(cached_tokens) / 1_000_000) * rates[2]
    )
    return round(cost, 8)


def default_trace_path() -> Path:
    env = os.environ.get("CADRE_TRACE_FILE")
    if env:
        return Path(env)
    bus_dir = os.environ.get("CADRE_BUS_DIR")
    if bus_dir:
        return Path(bus_dir) / "traces.jsonl"
    return ROOT / ".cadre" / "traces.jsonl"


def _new_trace_id() -> str:
    return uuid.uuid4().hex  # 32 hex chars (W3C 128-bit)


def _new_span_id() -> str:
    return uuid.uuid4().hex[:16]  # 16 hex chars (W3C 64-bit)


@dataclass
class Span:
    name: str
    trace_id: str
    span_id: str = field(default_factory=_new_span_id)
    parent_span_id: str | None = None
    start_time_ns: int = field(default_factory=time.time_ns)
    end_time_ns: int | None = None
    status: str = "ok"
    error: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def set_attributes(self, attrs: dict[str, Any]) -> None:
        self.attributes.update(attrs)

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        self.events.append({
            "name": name,
            "time_ns": time.time_ns(),
            "attributes": dict(attributes or {}),
        })

    def record_exception(self, exc: BaseException) -> None:
        self.status = "error"
        self.error = f"{type(exc).__name__}: {exc}"
        self.add_event("exception", {"type": type(exc).__name__, "message": str(exc)})

    def finish(self) -> None:
        if self.end_time_ns is None:
            self.end_time_ns = time.time_ns()

    @property
    def duration_ms(self) -> float:
        end = self.end_time_ns if self.end_time_ns is not None else time.time_ns()
        return round((end - self.start_time_ns) / 1_000_000, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "cadre.otel.v2",
            "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "start_time_ns": self.start_time_ns,
            "end_time_ns": self.end_time_ns,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "error": self.error,
            "attributes": self.attributes,
            "events": self.events,
        }


class Tracer:
    """Lightweight unified tracer that writes JSONL spans and optionally mirrors to OTel SDK."""

    def __init__(
        self,
        trace_file: Path | str | None = None,
        trace_id: str | None = None,
        service_name: str = "cadre",
        enable_otel_sdk: bool = True,
        parent_span_id: str | None = None,
    ):
        self.trace_file = Path(trace_file) if trace_file else default_trace_path()
        self.trace_id = trace_id or _new_trace_id()
        self.service_name = service_name
        self.parent_span_id = parent_span_id
        self._stack: list[Span] = []
        self.recorded: list[dict[str, Any]] = []
        self._otel_tracer = self._init_otel_sdk() if enable_otel_sdk else None

    def _init_otel_sdk(self) -> Any:
        try:
            from opentelemetry import trace as otel_trace  # type: ignore
            return otel_trace.get_tracer(self.service_name, "2.0.0")
        except Exception:
            return None

    @property
    def current_span(self) -> Span | None:
        return self._stack[-1] if self._stack else None

    @contextlib.contextmanager
    def span(self, name: str, attributes: dict[str, Any] | None = None) -> Iterator[Span]:
        parent = self._stack[-1].span_id if self._stack else self.parent_span_id
        sp = Span(
            name=name,
            trace_id=self.trace_id,
            parent_span_id=parent,
            attributes={"service.name": self.service_name, **(attributes or {})},
        )
        self._stack.append(sp)
        otel_cm = self._otel_tracer.start_as_current_span(name) if self._otel_tracer else contextlib.nullcontext()
        try:
            with otel_cm as otel_span:
                try:
                    yield sp
                except BaseException as exc:
                    sp.record_exception(exc)
                    raise
                finally:
                    sp.finish()
                    if otel_span is not None:
                        for k, v in sp.attributes.items():
                            if isinstance(v, (str, int, float, bool)):
                                otel_span.set_attribute(k, v)
        finally:
            self._stack.pop()
            self._export(sp)

    def _export(self, sp: Span) -> None:
        row = sp.to_dict()
        self.recorded.append(row)
        self.trace_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.trace_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


def load_spans(trace_file: Path | str | None = None, trace_id: str | None = None) -> list[dict[str, Any]]:
    """Read spans from a JSONL trace file, optionally filtered to one trace_id."""
    path = Path(trace_file) if trace_file else default_trace_path()
    if not path.exists():
        return []
    spans: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if trace_id is None or row.get("trace_id") == trace_id:
            spans.append(row)
    return spans


def analyze_traces(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute token/cost attribution, routing distribution, Karen gate counts, and bloat warnings."""
    traces: set[str] = set()
    savings = {"tasks": 0, "tokens_used": 0, "tokens_saved": 0, "cache_hits": 0, "escalations": 0}
    total_prompt = 0
    total_completion = 0
    total_cached = 0
    total_cost = 0.0
    llm_calls = 0
    tool_calls = 0
    tier_counts: dict[str, int] = {}
    karen_decisions: dict[str, int] = {}
    bloat_warnings: list[dict[str, Any]] = []
    cache_hits = 0
    tokens_saved = 0
    bus_tasks = 0
    by_model: dict[str, dict[str, Any]] = {}

    for sp in spans:
        tid = sp.get("trace_id")
        if tid:
            traces.add(tid)
        name = sp.get("name", "")
        attrs = sp.get("attributes") or {}

        if name == "bus.task":
            bus_tasks += 1

        if attrs.get("llm.cache_hit"):
            cache_hits += 1
            tokens_saved += int(attrs.get("llm.tokens_saved", 0))

        elif name == "router.route":
            tier_key = f"tier_{attrs.get('router.tier', 'unknown')}"
            tier_counts[tier_key] = tier_counts.get(tier_key, 0) + 1

        elif name == "llm.call":
            llm_calls += 1
            pt = int(attrs.get("llm.prompt_tokens", 0))
            ct = int(attrs.get("llm.completion_tokens", 0))
            cached = int(attrs.get("llm.cached_tokens", 0))
            cost = float(attrs.get("llm.cost_usd", 0.0))
            model = str(attrs.get("llm.model", "unknown"))

            total_prompt += pt
            total_completion += ct
            total_cached += cached
            total_cost += cost

            m_entry = by_model.setdefault(model, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0})
            m_entry["calls"] += 1
            m_entry["prompt_tokens"] += pt
            m_entry["completion_tokens"] += ct
            m_entry["cost_usd"] = round(m_entry["cost_usd"] + cost, 8)

            ratio = (pt / ct) if ct > 0 else float(pt)
            if pt >= BLOAT_PROMPT_TOKEN_THRESHOLD or (pt > 500 and ratio >= BLOAT_RATIO_THRESHOLD):
                bloat_warnings.append({
                    "trace_id": tid,
                    "span_id": sp.get("span_id"),
                    "model": model,
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "prompt_to_completion_ratio": round(ratio, 2),
                })

        elif name == "task.tokens":
            savings["tasks"] += 1
            savings["tokens_used"] += int(attrs.get("task.tokens_used", 0))
            savings["tokens_saved"] += int(attrs.get("task.tokens_saved", 0))
            savings["cache_hits"] += bool(attrs.get("task.cache_hit"))
            savings["escalations"] += bool(attrs.get("task.escalated"))

        elif name == "tool.exec":
            tool_calls += 1

        elif name == "karen.gate":
            dec = str(attrs.get("karen.decision", "unknown"))
            karen_decisions[dec] = karen_decisions.get(dec, 0) + 1

    cache_hit_rate = round((total_cached / total_prompt), 4) if total_prompt > 0 else 0.0
    return {
        "trace_count": len(traces),
        "span_count": len(spans),
        "llm_calls": llm_calls,
        "tool_calls": tool_calls,
        "bus_tasks": bus_tasks,
        "cache_hits": cache_hits,
        "cache_tokens_saved": tokens_saved,
        "tokens": {
            "prompt": total_prompt,
            "completion": total_completion,
            "cached": total_cached,
            "total": total_prompt + total_completion,
            "cache_hit_rate": cache_hit_rate,
        },
        "total_cost_usd": round(total_cost, 6),
        "savings": savings,
        "tier_counts": tier_counts,
        "karen_decisions": karen_decisions,
        "by_model": by_model,
        "bloat_warnings": bloat_warnings,
    }
