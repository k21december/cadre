"""Read recorded traces: list them, print one as a tree, diff two, or export OTLP/JSON."""
from __future__ import annotations

import difflib
from typing import Any

COMPARED = ("bus.status", "router.tier", "router.worker", "karen.decision", "llm.model",
            "llm.prompt_tokens", "llm.completion_tokens", "llm.cache_hit", "tool.name",
            "workflow.name", "agent.status")


def group_traces(spans: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Spans by trace_id, oldest trace first, each sorted by start time."""
    traces: dict[str, list[dict[str, Any]]] = {}
    for span in sorted(spans, key=lambda s: s.get("start_time_ns") or 0):
        traces.setdefault(str(span.get("trace_id", "unknown")), []).append(span)
    return traces


def find_trace(spans: list[dict[str, Any]], prefix: str | None) -> list[dict[str, Any]]:
    """The one trace whose id starts with prefix (the latest when prefix is empty)."""
    traces = group_traces(spans)
    if not traces:
        raise ValueError("no recorded traces found")
    if not prefix:
        return list(traces.values())[-1]
    matches = [rows for tid, rows in traces.items() if tid.startswith(prefix)]
    if len(matches) != 1:
        raise ValueError(f"trace id {prefix!r} matches {len(matches)} traces")
    return matches[0]


def _detail(attrs: dict[str, Any]) -> str:
    return " ".join(f"{k}={attrs[k]}" for k in COMPARED if attrs.get(k) not in (None, ""))


def tree_lines(spans: list[dict[str, Any]]) -> list[str]:
    ids = {s.get("span_id") for s in spans}
    children: dict[Any, list[dict[str, Any]]] = {}
    for span in spans:
        parent = span.get("parent_span_id")
        children.setdefault(parent if parent in ids else None, []).append(span)
    lines: list[str] = []

    def walk(parent: Any, depth: int) -> None:
        for s in children.get(parent, []):
            mark = "  ERROR " + str(s.get("error")) if s.get("status") == "error" else ""
            lines.append(f"{'  ' * depth}{s.get('name')} ({s.get('duration_ms', 0):.1f} ms) "
                         f"{_detail(s.get('attributes') or {})}{mark}".rstrip())
            walk(s.get("span_id"), depth + 1)

    walk(None, 0)
    return lines


def diff_traces(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> list[str]:
    """Differences in span sequence and in decisions/tokens. Ids and timings are ignored."""
    def rows(spans):
        return [f"{s.get('name')} status={s.get('status')} {_detail(s.get('attributes') or {})}" for s in spans]

    return [line for line in difflib.unified_diff(rows(a), rows(b), "a", "b", lineterm="", n=0)
            if not line.startswith("@@")]


def _value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": value if isinstance(value, str) else repr(value)}


def _attributes(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"key": k, "value": _value(v)} for k, v in attrs.items()]


def to_otlp(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """OTLP/JSON, the body an OpenTelemetry collector accepts at /v1/traces."""
    out = []
    for s in spans:
        row = {
            "traceId": s.get("trace_id"), "spanId": s.get("span_id"), "name": s.get("name"), "kind": 1,
            "startTimeUnixNano": str(s.get("start_time_ns")),
            "endTimeUnixNano": str(s.get("end_time_ns")),
            "attributes": _attributes(s.get("attributes") or {}),
            "events": [{"name": e.get("name"), "timeUnixNano": str(e.get("time_ns")),
                        "attributes": _attributes(e.get("attributes") or {})}
                       for e in s.get("events") or []],
            "status": {"code": 2, "message": str(s.get("error"))} if s.get("status") == "error" else {"code": 1},
        }
        if s.get("parent_span_id"):
            row["parentSpanId"] = s["parent_span_id"]
        out.append(row)
    return {"resourceSpans": [{
        "resource": {"attributes": _attributes({"service.name": "cadre"})},
        "scopeSpans": [{"scope": {"name": "cadre"}, "spans": out}],
    }]}
