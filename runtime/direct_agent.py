"""Lightweight, zero-bloat direct tool-calling agent loop for Cadre v2.

Eliminates "call-of-a-call" wrapper overhead by talking straight to any Provider,
routing every tool call through Karen's kernel gate (with origin taint tracking),
enforcing hard per-run spend caps, and emitting unified OpenTelemetry spans.
"""
from __future__ import annotations

import ast
import json
import operator
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from karen.karen_gate import decide_v2, is_tainted
from telemetry.otel import Tracer
from .cache import ResponseCache, fingerprint
from .context import compact_messages
from .plugins import PluginRegistry, select_tools_for_task
from .providers import Provider, provider_from_env
from .tokenomics import cap_tokens, compact_output, est_tokens, slice_text

COMPACT_SYSTEM_PROMPT = (
    "You are a focused Cadre v2 worker. Answer directly and concisely. "
    "Use tools only when needed. Never attempt side-effect actions without approval."
)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]
    action_kind: str = "read"
    side_effect: bool = False

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self._tools: dict[str, Tool] = {}
        for t in tools or []:
            self.register(t)

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values()]


_SAFE_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def safe_math_eval(expr: str) -> float:
    """Evaluate a pure arithmetic expression safely using Python's AST."""
    tree = ast.parse(expr.strip(), mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = _eval(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
            left, right = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("exponent too large")
            return float(_SAFE_OPS[type(node.op)](left, right))
        raise ValueError(f"unsupported expression element: {type(node).__name__}")

    return _eval(tree)


def default_tools(workspace: Path | str | None = None) -> ToolRegistry:
    """Register safe, read-only local tools scoped to the workspace."""
    root = Path(workspace or Path.cwd()).resolve()

    def _resolve_in_root(rel: str) -> Path:
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise ValueError("path escapes workspace root")
        return target

    def _private(p: Path) -> bool:
        rel = p.relative_to(root)
        for part in rel.parts:
            low = part.lower()
            if low in {".git", ".cadre", ".venv", ".ssh", ".aws", "secrets.env"}:
                return True
            if low == ".env" or (low.startswith(".env.") and low != ".env.example"):
                return True
        if rel.as_posix() in {"config.json", "profile.json"}:
            return True
        return p.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}

    def _read_file(args: dict[str, Any]) -> str:
        p = _resolve_in_root(str(args.get("path", "")))
        if _private(p):
            return "error: access to private configuration or credentials is denied"
        if not p.is_file():
            return f"error: file not found: {args.get('path')}"
        text = p.read_text(encoding="utf-8", errors="replace")
        text = slice_text(text, start=int(args.get("start_line") or 0) or None,
                          end=int(args.get("end_line") or 0) or None,
                          symbol=str(args.get("symbol") or "") or None,
                          pattern=str(args.get("pattern") or "") or None)
        return cap_tokens(text, 1000)

    def _list_files(args: dict[str, Any]) -> str:
        sub = str(args.get("path", ".") or ".")
        p = _resolve_in_root(sub)
        if not p.is_dir():
            return f"error: directory not found: {sub}"
        entries = sorted(item.name + ("/" if item.is_dir() else "") for item in p.iterdir())
        return "\n".join(entries[:100])

    def _math(args: dict[str, Any]) -> str:
        val = safe_math_eval(str(args.get("expression", "")))
        return str(int(val) if val.is_integer() else round(val, 6))

    def _git_status(_args: dict[str, Any]) -> str:
        proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(root),
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        return proc.stdout.strip() or "(clean working tree)"

    return ToolRegistry([
        Tool(
            name="read_file",
            description="Read a workspace file, or only some lines, one symbol, or regex matches.",
            parameters={"type": "object", "properties": {
                "path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
                "symbol": {"type": "string"}, "pattern": {"type": "string"}}, "required": ["path"]},
            handler=_read_file,
            action_kind="read",
        ),
        Tool(
            name="list_files",
            description="List files in a workspace directory.",
            parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            handler=_list_files,
            action_kind="read",
        ),
        Tool(
            name="math_eval",
            description="Evaluate a pure arithmetic expression.",
            parameters={"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]},
            handler=_math,
            action_kind="compute",
        ),
        Tool(
            name="git_status",
            description="Show short git status for the workspace.",
            parameters={"type": "object", "properties": {}},
            handler=_git_status,
            action_kind="inspect",
        ),
    ])


@dataclass
class AgentResult:
    status: str  # "done" | "blocked" | "waiting-approval" | "budget-exceeded" | "max-steps"
    output: str
    steps: int
    total_tokens: int
    total_cost_usd: float
    trace_id: str
    origin: str
    tainted: bool
    pending_action: dict[str, Any] | None = None
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = "stop"


_CORE_HINTS = {
    "read_file": r"\b(read|file|code|function|class|explain|review|fix|bug)\b|\w\.\w{1,4}\b",
    "list_files": r"\b(list|files|folder|director|project|repo)",
    "math_eval": r"\b(calculat|sum|total|multiply|divide|percent|average)|\d\s*[-+*/]\s*\d",
    "git_status": r"\b(git|uncommitted|changes|diff|commit)",
}


def match_tools(goal: str, schemas: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """Pick 1..limit schemas for this task, in a stable order so the prompt prefix can be cached."""
    words = set(re.findall(r"[a-z]{3,}", goal.lower()))

    def score(s: dict[str, Any]) -> int:
        hint = _CORE_HINTS.get(s["name"])
        if hint:
            return 3 * len(re.findall(hint, goal, re.I))
        text = f"{s['name'].replace('_', ' ')} {s.get('description', '')}".lower()
        return len(words & set(re.findall(r"[a-z]{3,}", text)))

    ranked = sorted((s for s in schemas if score(s) > 0), key=lambda s: (-score(s), s["name"]))[:limit]
    if not ranked:
        ranked = [s for s in schemas if s["name"] in ("read_file", "list_files")] or schemas[:1]
    return sorted(ranked, key=lambda s: s["name"])


class DirectAgent:
    """Direct-to-model tool-calling runtime with Karen gating and OTel tracing."""

    def __init__(
        self,
        provider: Provider | None = None,
        tools: ToolRegistry | None = None,
        system_prompt: str = COMPACT_SYSTEM_PROMPT,
        max_steps: int = 6,
        max_budget_usd: float = 0.50,
        tracer: Tracer | None = None,
        plugin_registry: PluginRegistry | None = None,
        max_lazy_tools: int = 3,
        cache: ResponseCache | None = None,
        max_task_tokens: int = 12000,
        max_tool_output_tokens: int = 1000,
    ):
        self.provider = provider or provider_from_env()
        self.tools = tools or default_tools()
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.max_budget_usd = max_budget_usd
        self.tracer = tracer
        self.plugin_registry = plugin_registry
        self.max_lazy_tools = max_lazy_tools
        self.cache = cache
        self.max_task_tokens = max_task_tokens
        self.max_tool_output_tokens = max_tool_output_tokens

    def run(self, goal: str, origin: str = "user") -> AgentResult:
        tracer = self.tracer or Tracer()
        tainted = is_tainted(origin)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": goal},
        ]
        base_schemas = self.tools.schemas()
        if self.plugin_registry is not None:
            selection = select_tools_for_task(
                goal,
                self.plugin_registry,
                max_tools=self.max_lazy_tools,
                extra_schemas=base_schemas,
            )
            tool_schemas = selection.selected_schemas
            tools_total = selection.total_tools
            tools_loaded = selection.loaded_tools
            schema_tokens_saved = selection.schema_tokens_saved
        else:
            tool_schemas = (match_tools(goal.split("\n--- ")[0], base_schemas, self.max_lazy_tools)
                            if len(base_schemas) > self.max_lazy_tools else base_schemas)
            tools_total = len(base_schemas)
            tools_loaded = len(tool_schemas)
            schema_tokens_saved = est_tokens(base_schemas) - est_tokens(tool_schemas)
        total_tokens = 0
        total_cost = 0.0
        tool_history: list[dict[str, Any]] = []
        seen_outputs: dict[str, str] = {}

        with tracer.span(
            "agent.run",
            {
                "agent.origin": origin,
                "agent.tainted": tainted,
                "agent.provider": self.provider.name,
                "agent.model": self.provider.model,
            },
        ) as run_span:
            for step in range(1, self.max_steps + 1):
                if total_cost >= self.max_budget_usd > 0:
                    run_span.set_attribute("agent.status", "budget-exceeded")
                    return AgentResult(
                        status="budget-exceeded",
                        output=f"Stopped: run cost ${total_cost:.4f} reached cap ${self.max_budget_usd:.4f}",
                        steps=step - 1,
                        total_tokens=total_tokens,
                        total_cost_usd=round(total_cost, 6),
                        trace_id=tracer.trace_id,
                        origin=origin,
                        tainted=tainted,
                        tool_history=tool_history,
                    )

                sent_messages = compact_messages(messages)
                prompt_estimate = sum(
                    est_tokens(m.get("content")) + est_tokens(m.get("tool_calls")) for m in sent_messages
                ) + est_tokens(tool_schemas)
                room = self.max_task_tokens - total_tokens - prompt_estimate
                if room < 64:
                    run_span.set_attribute("agent.status", "budget-exceeded")
                    return AgentResult(
                        status="budget-exceeded",
                        output=f"Stopped: task would pass its cap of {self.max_task_tokens} tokens",
                        steps=step - 1,
                        total_tokens=total_tokens,
                        total_cost_usd=round(total_cost, 6),
                        trace_id=tracer.trace_id,
                        origin=origin,
                        tainted=tainted,
                        tool_history=tool_history,
                    )

                with tracer.span(
                    "llm.call",
                    {
                        "llm.provider": self.provider.name,
                        "llm.model": self.provider.model,
                        "llm.step": step,
                    },
                ) as llm_span:
                    key = fingerprint(self.provider.name, self.provider.model, sent_messages, tool_schemas)
                    hit = self.cache.get(key) if self.cache else None
                    if hit:
                        llm_span.set_attributes({
                            "llm.cache_hit": True,
                            "llm.tokens_saved": hit.get("total_tokens", 0),
                            "llm.response_preview": str(hit.get("content", ""))[:200],
                        })
                        run_span.set_attribute("agent.status", "done")
                        return AgentResult(
                            status="done", output=str(hit.get("content", "")), steps=step,
                            total_tokens=total_tokens, total_cost_usd=round(total_cost, 6),
                            trace_id=tracer.trace_id, origin=origin, tainted=tainted,
                            tool_history=tool_history,
                        )
                    resp = self.provider.chat(sent_messages, tools=tool_schemas or None,
                                              max_tokens=min(1024, room))
                    # an answer cut off by the token cap is not worth replaying
                    if self.cache and resp.content and not resp.tool_calls and resp.finish_reason != "length":
                        self.cache.put(key, resp.content, resp.usage.total_tokens)
                    total_tokens += resp.usage.total_tokens
                    total_cost += resp.cost_usd
                    llm_span.set_attributes({
                        "llm.prompt_tokens": resp.usage.prompt_tokens,
                        "llm.completion_tokens": resp.usage.completion_tokens,
                        "llm.cached_tokens": resp.usage.cached_tokens,
                        "llm.cost_usd": resp.cost_usd,
                        "llm.tool_call_count": len(resp.tool_calls),
                        "llm.tools_total": tools_total,
                        "llm.tools_loaded": tools_loaded,
                        "llm.schema_tokens_saved": schema_tokens_saved,
                        "llm.response_preview": (resp.content or "")[:200],
                    })

                if not resp.tool_calls:
                    run_span.set_attribute("agent.status", "done")
                    return AgentResult(
                        status="done",
                        output=resp.content,
                        finish_reason=resp.finish_reason,
                        steps=step,
                        total_tokens=total_tokens,
                        total_cost_usd=round(total_cost, 6),
                        trace_id=tracer.trace_id,
                        origin=origin,
                        tainted=tainted,
                        tool_history=tool_history,
                    )

                messages.append({
                    "role": "assistant",
                    "content": resp.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                        }
                        for tc in resp.tool_calls
                    ],
                })

                for tc in resp.tool_calls:
                    tool = self.tools.get(tc.name)
                    plugin_tool = self.plugin_registry.get_tool(tc.name) if (tool is None and self.plugin_registry) else None
                    if tool is None and plugin_tool is None:
                        out = f"error: unknown tool '{tc.name}'"
                        tool_history.append({"tool": tc.name, "args": tc.arguments, "status": "unknown"})
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})
                        continue
                    if tool is None and plugin_tool is not None:
                        tool = Tool(
                            name=plugin_tool.name,
                            description=plugin_tool.description,
                            parameters=plugin_tool.parameters,
                            handler=lambda args, pt=plugin_tool: (
                f"error: plugin '{pt.plugin_name}' only declares tool '{pt.name}'; "
                "no executable integration is connected"
            ),
                            action_kind=plugin_tool.action_kind,
                            side_effect=plugin_tool.side_effect,
                        )

                    action = {
                        **tc.arguments,
                        "kind": tool.action_kind,
                        "side_effect": tool.side_effect,
                        "tool": tool.name,
                    }
                    # Spending limits and scan results come from policy, not model arguments.
                    action.pop("cap", None)
                    action.pop("leaks", None)
                    action.pop("origin", None)
                    decision, why = decide_v2(action, origin=origin, tracer=tracer)
                    if decision != "approve":
                        status = "blocked" if decision == "block" else "waiting-approval"
                        tool_history.append({
                            "tool": tool.name,
                            "args": tc.arguments,
                            "status": status,
                            "why": why,
                        })
                        run_span.set_attribute("agent.status", status)
                        return AgentResult(
                            status=status,
                            output=f"Karen {decision} on tool '{tool.name}': {why}",
                            steps=step,
                            total_tokens=total_tokens,
                            total_cost_usd=round(total_cost, 6),
                            trace_id=tracer.trace_id,
                            origin=origin,
                            tainted=tainted,
                            pending_action=action,
                            tool_history=tool_history,
                        )

                    with tracer.span(
                        "tool.exec",
                        {"tool.name": tool.name, "tool.args": tc.arguments},
                    ) as tool_span:
                        try:
                            raw_out = tool.handler(tc.arguments)
                            out_str = raw_out if isinstance(raw_out, str) else json.dumps(raw_out)
                        except Exception as exc:
                            tool_span.record_exception(exc)
                            out_str = f"error: {type(exc).__name__}: {exc}"
                        tool_span.set_attribute("tool.output_preview", out_str[:300])

                    tool_history.append({"tool": tool.name, "args": tc.arguments, "status": "ok", "output": out_str})
                    sent = compact_output(out_str, self.max_tool_output_tokens)
                    if sent in seen_outputs and est_tokens(sent) > 40:
                        sent = f"[unchanged: identical to the result of call {seen_outputs[sent]}]"
                    else:
                        seen_outputs[sent] = tc.id
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": sent})

            run_span.set_attribute("agent.status", "max-steps")
            return AgentResult(
                status="max-steps",
                output=f"Stopped after reaching max_steps={self.max_steps}",
                steps=self.max_steps,
                total_tokens=total_tokens,
                total_cost_usd=round(total_cost, 6),
                trace_id=tracer.trace_id,
                origin=origin,
                tainted=tainted,
                tool_history=tool_history,
            )
