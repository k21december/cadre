#!/usr/bin/env python3
"""Built-in CLI frontend for Cadre v2 (zero Grok Bot or Claude Code required).

Commands:
  cadre chat [prompt]          One-shot or interactive direct-to-model chat
  cadre route <goal>           Show Tier 0/1/2 routing decision + token/cost estimate
  cadre run <goal>             Route and execute via Tier 0 or DirectAgent (or --bus)
  cadre status                 Show bus tasks, pending Karen approvals, sandbox, traces
  cadre approve <task_id>      Approve a held Karen gate on the task bus
  cadre deny <task_id>         Deny a held Karen gate on the task bus
  cadre trace stats            Show token/cost attribution and prompt-bloat warnings
  cadre trace replay [id]      Deterministically replay a recorded trace offline for $0
  cadre sandbox check          Inspect Docker/Podman isolation availability and policy
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.bus import Bus
from jarvis.router import TIER_0_DETERMINISTIC, execute_tier0, route
from runtime.direct_agent import DirectAgent, default_tools
from runtime.plugins import PluginRegistry, detect_local_mcp_configs, select_tools_for_task
from runtime.providers import provider_from_env
from sandbox.runner import SandboxRunner
from telemetry.otel import Tracer, analyze_traces, default_trace_path, load_spans
from telemetry.replay import replay_trace


def _execute_goal(
    goal: str,
    *,
    origin: str = "user",
    provider_name: str | None = None,
    model: str | None = None,
    force_tier: int | None = None,
    max_budget_usd: float = 0.50,
    trace_file: Path | None = None,
    workspace: Path | None = None,
) -> dict:
    tracer = Tracer(trace_file=trace_file)
    with tracer.span("frontend.cli", {"cli.origin": origin}):
        decision = route(goal, origin=origin, force_tier=force_tier, tracer=tracer)
        if decision.tier == TIER_0_DETERMINISTIC and decision.handler:
            out = execute_tier0(decision, goal, workdir=workspace or ROOT, tracer=tracer)
            return {
                "status": "done",
                "tier": 0,
                "worker": "deterministic",
                "reason": decision.reason,
                "output": out,
                "tokens": 0,
                "cost_usd": 0.0,
                "trace_id": tracer.trace_id,
            }

        provider = provider_from_env(provider_name=provider_name, model=model, tier=decision.tier)
        agent = DirectAgent(
            provider=provider,
            tools=default_tools(workspace or ROOT),
            max_budget_usd=max_budget_usd,
            tracer=tracer,
        )
        res = agent.run(goal, origin=origin)
        return {
            "status": res.status,
            "tier": decision.tier,
            "worker": decision.worker,
            "provider": provider.name,
            "model": provider.model,
            "reason": decision.reason,
            "output": res.output,
            "tokens": res.total_tokens,
            "cost_usd": res.total_cost_usd,
            "trace_id": res.trace_id,
            "pending_action": res.pending_action,
        }


def _cmd_chat(args: argparse.Namespace) -> int:
    if args.prompt:
        goal = " ".join(args.prompt).strip()
        res = _execute_goal(
            goal,
            origin=args.origin,
            provider_name=args.provider,
            model=args.model,
            force_tier=args.tier,
            trace_file=Path(args.trace_file) if args.trace_file else None,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"[tier {res['tier']} / {res['worker']} | {res['tokens']} tok | ${res['cost_usd']:.4f}]")
            print(res["output"])
        return 0 if res["status"] == "done" else 1

    print("Cadre v2 interactive CLI (type 'exit' or 'quit' to leave)")
    while True:
        try:
            line = input("cadre> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in ("exit", "quit", ":q"):
            return 0
        res = _execute_goal(
            line,
            origin=args.origin,
            provider_name=args.provider,
            model=args.model,
            force_tier=args.tier,
            trace_file=Path(args.trace_file) if args.trace_file else None,
        )
        print(f"[tier {res['tier']} / {res['worker']} | {res['tokens']} tok | ${res['cost_usd']:.4f} | trace {res['trace_id'][:8]}]")
        print(res["output"])


def _cmd_route(args: argparse.Namespace) -> int:
    goal = " ".join(args.goal).strip()
    tracer = Tracer(trace_file=Path(args.trace_file)) if args.trace_file else None
    reg = PluginRegistry.load_default(args.plugins_file) if getattr(args, "plugins_file", None) else PluginRegistry.load_default()
    dec = route(goal, origin=args.origin, force_tier=args.tier, tracer=tracer, plugin_registry=reg)
    if args.json:
        print(json.dumps(dec.to_dict(), indent=2))
    else:
        suffix = f" ({dec.handler})" if dec.handler else (f" [plugin: {dec.plugin_name}]" if dec.plugin_name else "")
        print(f"Tier {dec.tier} -> {dec.worker}{suffix}")
        print(f"Reason: {dec.reason}")
        print(f"Estimate: ~{dec.estimated_tokens} tokens, ~${dec.estimated_cost_usd:.4f} | origin={dec.origin} tainted={dec.tainted}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    goal = " ".join(args.goal).strip()
    if args.bus:
        bus = Bus(Path(args.bus_dir) if args.bus_dir else None)
        dec = route(goal, origin=args.origin, force_tier=args.tier)
        worker = "dume" if dec.worker == "deterministic" else dec.worker
        task = bus.add(worker, goal, action=args.action, priority=args.priority, origin=args.origin)
        print(json.dumps({"dispatched": task, "routing": dec.to_dict()}, indent=2))
        return 0

    res = _execute_goal(
        goal,
        origin=args.origin,
        provider_name=args.provider,
        model=args.model,
        force_tier=args.tier,
        max_budget_usd=args.budget,
        trace_file=Path(args.trace_file) if args.trace_file else None,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"[{res['status']}] tier={res['tier']} worker={res['worker']} tokens={res['tokens']} cost=${res['cost_usd']:.4f} trace={res['trace_id'][:8]}")
        print(res["output"])
    return 0 if res["status"] == "done" else 1


def _cmd_status(args: argparse.Namespace) -> int:
    bus = Bus(Path(args.bus_dir) if args.bus_dir else None)
    tasks = bus.state()
    pending = [t for t in tasks if t["status"] == "waiting-approval"]
    sandbox = SandboxRunner(auto_detect=False).status()
    tpath = Path(args.trace_file) if args.trace_file else default_trace_path()
    stats = analyze_traces(load_spans(tpath))

    payload = {
        "tasks_total": len(tasks),
        "pending_approvals": pending,
        "sandbox": sandbox,
        "traces": {
            "trace_count": stats["trace_count"],
            "llm_calls": stats["llm_calls"],
            "total_tokens": stats["tokens"]["total"],
            "total_cost_usd": stats["total_cost_usd"],
            "bloat_warnings": len(stats["bloat_warnings"]),
        },
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"Tasks: {len(tasks)} total, {len(pending)} waiting Karen approval")
    for t in pending:
        print(f"  [APPROVE?] {t['id']} ({t['worker']}, action={t.get('action')}): {t['goal']} -- {t.get('result')}")
    print(f"Sandbox: {sandbox['isolation_mode']} (image={sandbox['image']}, cap_drop=ALL, ro_control_plane={sandbox['read_only_control_plane']})")
    print(f"Traces: {stats['trace_count']} runs, {stats['llm_calls']} LLM calls, {stats['tokens']['total']} tokens, ${stats['total_cost_usd']:.4f}")
    return 0


def _cmd_approve_deny(args: argparse.Namespace, approve: bool) -> int:
    bus = Bus(Path(args.bus_dir) if args.bus_dir else None)
    row = bus.approve(args.task_id, note=args.note) if approve else bus.deny(args.task_id, note=args.note)
    if args.json:
        print(json.dumps(row, indent=2))
    else:
        print(f"{row['task']}: {row['status']} ({row.get('why', '')})")
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    tpath = Path(args.file) if args.file else default_trace_path()
    if args.trace_cmd == "stats":
        spans = load_spans(tpath)
        stats = analyze_traces(spans)
        if args.json:
            print(json.dumps(stats, indent=2))
        else:
            print(f"Traces: {stats['trace_count']} | Spans: {stats['span_count']} | LLM calls: {stats['llm_calls']} | Tools: {stats['tool_calls']}")
            tok = stats["tokens"]
            print(f"Tokens: {tok['total']} total ({tok['prompt']} prompt, {tok['completion']} completion, {tok['cached']} cached, {tok['cache_hit_rate']*100:.1f}% hit)")
            print(f"Cost: ${stats['total_cost_usd']:.6f} | Tiers: {stats['tier_counts']} | Karen: {stats['karen_decisions']}")
            if stats["bloat_warnings"]:
                print(f"Prompt-bloat warnings: {len(stats['bloat_warnings'])}")
                for w in stats["bloat_warnings"]:
                    print(f"  - trace {w['trace_id'][:8]} ({w['model']}): {w['prompt_tokens']} prompt / {w['completion_tokens']} completion (ratio {w['prompt_to_completion_ratio']}x)")
        return 0

    if args.trace_cmd == "replay":
        report = replay_trace(trace_file=tpath, trace_id=args.trace_id)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            verdict = "PASS" if report.passed else "FAIL (regression detected)"
            print(f"Replay [{verdict}] trace={report.trace_id} | spans={report.spans_replayed} | cost_saved=${report.cost_saved_usd:.6f}")
            print(f"Mocked: {report.llm_calls_mocked} LLM calls, {report.tool_calls_mocked} tools | Rechecked: {report.karen_gates_rechecked} Karen gates, {report.routes_rechecked} routes")
            for d in report.diffs:
                print(f"  [{d.severity.upper()}] {d.span_name}.{d.field}: recorded={d.recorded!r} -> replayed={d.replayed!r}")
        return 0 if report.passed else 1
    return 2


def _cmd_plugins(args: argparse.Namespace) -> int:
    if args.plugins_cmd == "list":
        reg = PluginRegistry.load_default(args.file)
        plugins = reg.list_plugins(enabled_only=not args.all)
        if args.json:
            print(json.dumps([p.to_dict() for p in plugins], indent=2))
        else:
            print(f"Registered plugins: {len(plugins)} ({len(reg.all_tools())} tools total)")
            for p in plugins:
                se = "side-effects" if p.side_effects else "read-only"
                print(f"  - {p.name} [{p.kind}] domains={','.join(p.domains)} ({p.latency_tier}/{p.cost_tier}, {se}, {len(p.tools)} tools)")
        return 0

    if args.plugins_cmd == "detect":
        paths = [Path(x) for x in args.paths] if args.paths else None
        detected = detect_local_mcp_configs(search_paths=paths)
        if args.json:
            print(json.dumps([p.to_dict() for p in detected], indent=2))
        else:
            print(f"Detected local MCP/plugin entries (names only, zero secrets read): {len(detected)}")
            for p in detected:
                print(f"  - {p.name} (from {p.source}) domains={','.join(p.domains)}")
        return 0

    if args.plugins_cmd == "match":
        reg = PluginRegistry.load_default(args.file)
        task = " ".join(args.task).strip()
        sel = select_tools_for_task(task, reg, max_tools=args.max_tools)
        if args.json:
            print(json.dumps(sel.to_dict(), indent=2))
        else:
            print(f"Matched plugins: {', '.join(p.name for p in sel.selected_plugins) or '(none)'}")
            print(f"Lazy tools loaded: {sel.loaded_tools}/{sel.total_tools} | Schema tokens saved: {sel.schema_tokens_saved} ({sel.loaded_schema_tokens}/{sel.total_schema_tokens} tokens)")
            for t in sel.selected_tools:
                tag = f"side-effect:{t.action_kind}" if t.side_effect else t.action_kind
                print(f"  - {t.name} ({t.plugin_name}, {tag})")
        return 0
    return 2


def _cmd_sandbox(args: argparse.Namespace) -> int:
    runner = SandboxRunner(auto_detect=True)
    info = runner.status()
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(f"Runtime: {info['container_runtime'] or 'none (will use scrubbed local-fallback)'}")
        print(f"Image: {info['image']} | non_root={info['non_root']} | drop_all_caps={info['drop_all_caps']} | ro_control_plane={info['read_only_control_plane']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cadre", description="Cadre v2 direct-to-model agent runtime CLI")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--bus-dir", help="Override .cadre bus directory")
    parser.add_argument("--trace-file", help="Override traces.jsonl path")
    sub = parser.add_subparsers(dest="command", required=True)

    p_chat = sub.add_parser("chat", help="One-shot or interactive direct-to-model chat")
    p_chat.add_argument("prompt", nargs="*", help="Prompt text (omit for interactive REPL)")
    p_chat.add_argument("--provider", help="Provider: auto|nvidia|openai|anthropic|openrouter|ollama|offline")
    p_chat.add_argument("--model", help="Override model name")
    p_chat.add_argument("--origin", default="user", help="Task origin for Karen taint tracking (default: user)")
    p_chat.add_argument("--tier", type=int, choices=(0, 1, 2), help="Force routing tier")

    p_route = sub.add_parser("route", help="Inspect deterministic-first routing without executing")
    p_route.add_argument("goal", nargs="+")
    p_route.add_argument("--origin", default="user")
    p_route.add_argument("--tier", type=int, choices=(0, 1, 2))
    p_route.add_argument("--plugins-file", help="Path to plugins.json")

    p_run = sub.add_parser("run", help="Route and execute a task")
    p_run.add_argument("goal", nargs="+")
    p_run.add_argument("--provider", help="Provider override")
    p_run.add_argument("--model", help="Model override")
    p_run.add_argument("--origin", default="user")
    p_run.add_argument("--tier", type=int, choices=(0, 1, 2))
    p_run.add_argument("--budget", type=float, default=0.50, help="Hard USD spend cap for this run")
    p_run.add_argument("--bus", action="store_true", help="Queue onto the local task bus instead of running inline")
    p_run.add_argument("--action", default="work", choices=("work", "email", "spend", "delete", "publish"))
    p_run.add_argument("--priority", default="normal", choices=("high", "normal", "low"))

    sub.add_parser("status", help="Show bus status, pending Karen approvals, sandbox, and trace stats")

    p_app = sub.add_parser("approve", help="Approve a task waiting on Karen's gate")
    p_app.add_argument("task_id")
    p_app.add_argument("--note", default="approved by owner via CLI")

    p_den = sub.add_parser("deny", help="Deny a task waiting on Karen's gate")
    p_den.add_argument("task_id")
    p_den.add_argument("--note", default="denied by owner via CLI")

    p_tr = sub.add_parser("trace", help="Inspect OTel traces or replay them offline for $0")
    tr_sub = p_tr.add_subparsers(dest="trace_cmd", required=True)
    p_ts = tr_sub.add_parser("stats", help="Aggregate token/cost/bloat/Karen metrics")
    p_ts.add_argument("--file", help="Path to traces.jsonl")
    p_trp = tr_sub.add_parser("replay", help="Deterministically replay a trace offline for $0")
    p_trp.add_argument("trace_id", nargs="?", help="Trace ID to replay (defaults to latest)")
    p_trp.add_argument("--file", help="Path to traces.jsonl")

    p_pl = sub.add_parser("plugins", help="Manage plugin/MCP registry and lazy tool-schema loading")
    pl_sub = p_pl.add_subparsers(dest="plugins_cmd", required=True)
    p_pl_list = pl_sub.add_parser("list", help="List declared plugins and tool counts")
    p_pl_list.add_argument("--file", help="Path to plugins.json")
    p_pl_list.add_argument("--all", action="store_true", help="Include disabled plugins")
    p_pl_det = pl_sub.add_parser("detect", help="Auto-detect local MCP server names (never reads secrets)")
    p_pl_det.add_argument("--paths", nargs="*", help="Optional explicit config paths to scan")
    p_pl_match = pl_sub.add_parser("match", help="Show which tools lazy-load for a task and tokens saved")
    p_pl_match.add_argument("task", nargs="+")
    p_pl_match.add_argument("--file", help="Path to plugins.json")
    p_pl_match.add_argument("--max-tools", type=int, default=3)

    p_sb = sub.add_parser("sandbox", help="Inspect container/VM backend isolation")
    sb_sub = p_sb.add_subparsers(dest="sandbox_cmd", required=True)
    sb_sub.add_parser("check", help="Check Docker/Podman availability and hardening policy")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "chat":
            return _cmd_chat(args)
        if args.command == "route":
            return _cmd_route(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "status":
            return _cmd_status(args)
        if args.command == "approve":
            return _cmd_approve_deny(args, approve=True)
        if args.command == "deny":
            return _cmd_approve_deny(args, approve=False)
        if args.command == "trace":
            return _cmd_trace(args)
        if args.command == "plugins":
            return _cmd_plugins(args)
        if args.command == "sandbox":
            return _cmd_sandbox(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
