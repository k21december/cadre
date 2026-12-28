"""Deterministic-first tiered router for Cadre v2.

Solves prompt bloat and unnecessary LLM burn with a strict 3-tier hierarchy:
  Tier 0 (deterministic): Plain Python/Bash handlers — 0 LLM tokens, $0.00.
  Tier 1 (dume):          Free/cheap direct API (NVIDIA Nemotron / Ollama / gpt-4o-mini)
                          for triage, grading, classification, summarization, short Q&A.
  Tier 2 (edith):         Frontier direct API (or optional CLI) reserved strictly for
                          complex multi-file engineering, architecture, and builds.

Every routing decision logs an explicit explanation, estimated tokens/cost,
origin taint state, and an OpenTelemetry router.route span.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from karen.karen_gate import is_tainted
from runtime.direct_agent import safe_math_eval
from runtime.plugins import PluginRegistry, match_best_connector

TIER_0_DETERMINISTIC = 0
TIER_1_DUME = 1
TIER_2_EDITH = 2

_MATH_RE = re.compile(
    r"^(?:what\s+is\s+|calc(?:ulate)?\s+|compute\s+|eval(?:uate)?\s+)?([0-9\s+*/%().-]+)\??$",
    re.IGNORECASE,
)
_GIT_STATUS_RE = re.compile(r"\b(git\s+status|working\s+tree\s+status|uncommitted\s+changes)\b", re.I)
_LIST_FILES_RE = re.compile(r"^(?:list|ls|show)\s+(?:files|dir|directory)(?:\s+in\s+(\S+))?$", re.I)
_TIME_RE = re.compile(r"\b(what\s+time|current\s+time|utc\s+time|today'?s?\s+date)\b", re.I)
_WORD_COUNT_RE = re.compile(r"^word\s*count\s*:\s*(.+)$", re.I | re.S)
_JSON_VALIDATE_RE = re.compile(r"^(?:validate|check)\s+json\s*:\s*(.+)$", re.I | re.S)

_TIER2_KEYWORDS = re.compile(
    r"\b("
    r"build\s+a|architect|refactor|multi-?file|implement\s+(?:a\s+)?(?:new\s+)?(?:feature|service|module|api|endpoint|system)"
    r"|migrate|rewrite|create\s+(?:a\s+)?(?:full|new)\s+(?:app|service|cli|library|package)"
    r"|debug\s+across|integration\s+tests?"
    r")\b",
    re.I,
)

_BROWSER_KEYWORDS = re.compile(
    r"\b(browser|playwright|click|fill\s+(?:out\s+)?(?:a\s+)?form|screenshot|open\s+webpage|navigate\s+to|log\s*in\s+to)\b",
    re.I,
)

_TIER1_KEYWORDS = re.compile(
    r"\b("
    r"triage|classify|label|grade|score|summarize|extract|categorize|rank|compare|draft|explain|translate"
    r")\b",
    re.I,
)


@dataclass
class RoutingDecision:
    tier: int
    worker: str  # "deterministic" | "dume" | "edith"
    reason: str
    estimated_tokens: int
    estimated_cost_usd: float
    origin: str = "user"
    tainted: bool = False
    handler: str | None = None
    plugin_name: str | None = None
    plugin_domain: str | None = None
    connector_preferred: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "worker": self.worker,
            "handler": self.handler,
            "plugin_name": self.plugin_name,
            "plugin_domain": self.plugin_domain,
            "connector_preferred": self.connector_preferred,
            "reason": self.reason,
            "estimated_tokens": self.estimated_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "origin": self.origin,
            "tainted": self.tainted,
        }


def _match_tier0(goal: str) -> tuple[str, str] | None:
    text = goal.strip()
    m = _MATH_RE.match(text)
    if m and any(ch in m.group(1) for ch in "+-*/%"):
        return "math_eval", "pure arithmetic expression handled deterministically with 0 LLM tokens"
    if _GIT_STATUS_RE.search(text) and len(text) < 80:
        return "git_status", "git status check handled deterministically via subprocess (0 LLM tokens)"
    if _LIST_FILES_RE.match(text):
        return "list_files", "directory listing handled deterministically (0 LLM tokens)"
    if _TIME_RE.search(text) and len(text) < 60:
        return "utc_time", "current UTC timestamp handled deterministically (0 LLM tokens)"
    if _WORD_COUNT_RE.match(text):
        return "word_count", "word/char count handled deterministically (0 LLM tokens)"
    if _JSON_VALIDATE_RE.match(text):
        return "json_validate", "JSON syntax validation handled deterministically (0 LLM tokens)"
    return None


def route(
    goal: str,
    *,
    origin: str = "user",
    force_tier: int | None = None,
    tracer: Any = None,
    plugin_registry: PluginRegistry | None = None,
) -> RoutingDecision:
    """Route a task to Tier 0 (deterministic), Tier 1 (DumE), or Tier 2 (Edith)."""
    if not goal or not goal.strip():
        raise ValueError("goal cannot be empty")
    tainted = is_tainted(origin)
    t0 = _match_tier0(goal)

    if force_tier is not None:
        if force_tier == TIER_0_DETERMINISTIC:
            decision = RoutingDecision(
                tier=0,
                worker="deterministic",
                handler=t0[0] if t0 else None,
                reason="forced to Tier 0 (deterministic)",
                estimated_tokens=0,
                estimated_cost_usd=0.0,
                origin=origin,
                tainted=tainted,
            )
        elif force_tier == TIER_1_DUME:
            decision = RoutingDecision(
                tier=1,
                worker="dume",
                reason="forced to Tier 1 (DumE direct API)",
                estimated_tokens=600,
                estimated_cost_usd=0.0,
                origin=origin,
                tainted=tainted,
            )
        elif force_tier == TIER_2_EDITH:
            decision = RoutingDecision(
                tier=2,
                worker="edith",
                reason="forced to Tier 2 (Edith frontier model)",
                estimated_tokens=4500,
                estimated_cost_usd=0.025,
                origin=origin,
                tainted=tainted,
            )
        else:
            raise ValueError(f"unknown tier: {force_tier}")
    elif t0 is not None:
        decision = RoutingDecision(
            tier=TIER_0_DETERMINISTIC,
            worker="deterministic",
            handler=t0[0],
            reason=t0[1],
            estimated_tokens=0,
            estimated_cost_usd=0.0,
            origin=origin,
            tainted=tainted,
        )
    elif _TIER2_KEYWORDS.search(goal):
        decision = RoutingDecision(
            tier=TIER_2_EDITH,
            worker="edith",
            reason="complex engineering/multi-file build keywords detected; routed to frontier Tier 2",
            estimated_tokens=4500,
            estimated_cost_usd=0.025,
            origin=origin,
            tainted=tainted,
        )
    elif plugin_registry is not None and match_best_connector(goal, plugin_registry)[0] is not None:
        plugin, dom, _score = match_best_connector(goal, plugin_registry)
        assert plugin is not None
        decision = RoutingDecision(
            tier=TIER_1_DUME,
            worker="dume",
            plugin_name=plugin.name,
            plugin_domain=dom,
            connector_preferred=True,
            reason=f"fast connector '{plugin.name}' matched domain '{dom}'; preferred over browser automation",
            estimated_tokens=450,
            estimated_cost_usd=0.0,
            origin=origin,
            tainted=tainted,
        )
    elif _BROWSER_KEYWORDS.search(goal):
        decision = RoutingDecision(
            tier=TIER_1_DUME,
            worker="klaus",
            reason="no matching connector plugin; falling back to browser automation (klaus)",
            estimated_tokens=1200,
            estimated_cost_usd=0.002,
            origin=origin,
            tainted=tainted,
        )
    elif _TIER1_KEYWORDS.search(goal):
        decision = RoutingDecision(
            tier=TIER_1_DUME,
            worker="dume",
            reason="triage/classification/summarization task routed to cheap/free Tier 1 (DumE)",
            estimated_tokens=500,
            estimated_cost_usd=0.0,
            origin=origin,
            tainted=tainted,
        )
    else:
        decision = RoutingDecision(
            tier=TIER_1_DUME,
            worker="dume",
            reason="default lightweight direct-API route (Tier 1 DumE) to avoid frontier token burn",
            estimated_tokens=600,
            estimated_cost_usd=0.0,
            origin=origin,
            tainted=tainted,
        )

    if tracer is not None:
        with tracer.span(
            "router.route",
            {
                "router.tier": decision.tier,
                "router.worker": decision.worker,
                "router.handler": decision.handler or "",
                "router.reason": decision.reason,
                "router.estimated_tokens": decision.estimated_tokens,
                "router.estimated_cost_usd": decision.estimated_cost_usd,
                "router.origin": decision.origin,
                "router.tainted": decision.tainted,
                "router.plugin": decision.plugin_name or "",
                "router.connector_preferred": decision.connector_preferred,
                "router.goal": goal,
            },
        ):
            pass

    return decision


def execute_tier0(
    decision: RoutingDecision,
    goal: str,
    workdir: Path | str | None = None,
    tracer: Any = None,
) -> str:
    """Execute a Tier 0 deterministic handler with 0 LLM tokens and $0.00 cost."""
    root = Path(workdir or Path.cwd()).resolve()
    handler = decision.handler

    def _run() -> str:
        if handler == "math_eval":
            m = _MATH_RE.match(goal.strip())
            if not m:
                raise ValueError("could not parse math expression")
            val = safe_math_eval(m.group(1))
            return str(int(val) if val.is_integer() else round(val, 6))
        if handler == "git_status":
            proc = subprocess.run(
                ["git", "status", "--short"],
                cwd=str(root),
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
            )
            return proc.stdout.strip() or "(clean working tree)"
        if handler == "list_files":
            m = _LIST_FILES_RE.match(goal.strip())
            sub = (m.group(1) if m and m.group(1) else ".")
            target = (root / sub).resolve()
            if target != root and root not in target.parents:
                raise ValueError("path escapes workspace root")
            if not target.is_dir():
                return f"not a directory: {sub}"
            return "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir()))
        if handler == "utc_time":
            return datetime.now(timezone.utc).isoformat(timespec="seconds")
        if handler == "word_count":
            m = _WORD_COUNT_RE.match(goal.strip())
            body = m.group(1).strip() if m else ""
            return json.dumps({"words": len(body.split()), "chars": len(body)})
        if handler == "json_validate":
            m = _JSON_VALIDATE_RE.match(goal.strip())
            raw = m.group(1).strip() if m else ""
            try:
                parsed = json.loads(raw)
                return f"valid JSON ({type(parsed).__name__})"
            except json.JSONDecodeError as exc:
                return f"invalid JSON: {exc.msg} at pos {exc.pos}"
        raise ValueError(f"no Tier 0 handler for {handler!r}")

    if tracer is not None:
        with tracer.span("tier0.exec", {"tier0.handler": handler or "unknown"}) as sp:
            out = _run()
            sp.set_attribute("tier0.output_preview", out[:200])
            return out
    return _run()
