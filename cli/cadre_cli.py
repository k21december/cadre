#!/usr/bin/env python3
"""Built-in CLI frontend for Cadre v2 (zero Grok Bot or Claude Code required).

Commands:
  cadre                        Home: workflows, recent traces, token savings
  cadre learn <prompt>         Do a browser task once with a model and save it as a workflow
  cadre <prompt>               Replay the learned workflow that matches (0 model tokens)
  cadre workflows run <name>   Run a workflow pack or a learned workflow
  cadre chat [prompt]          One-shot or interactive direct-to-model chat
  cadre route <goal>           Show Tier 0/1/2 routing decision + token/cost estimate
  cadre run <goal>             Route and execute via Tier 0 or DirectAgent (or --bus)
  cadre status                 Show bus tasks, pending Karen approvals, sandbox, traces
  cadre approve <task_id>      Approve a held Karen gate on the task bus
  cadre deny <task_id>         Deny a held Karen gate on the task bus
  cadre trace stats            Show token/cost attribution and prompt-bloat warnings
  cadre trace replay [id]      Deterministically replay a recorded trace offline for $0
  cadre trace list|show|diff|export  Inspect, compare and export traces
  cadre sandbox check          Inspect Docker/Podman isolation availability and policy
"""
from __future__ import annotations

import argparse
import urllib.parse
import os
import re
import urllib.error
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.console import run_console
from jarvis.bus import Bus
from jarvis.router import TIER_0_DETERMINISTIC, route
from karen.karen_gate import is_tainted
from runtime import learned
from runtime.bench import format_report, run_benchmark
from runtime.direct_agent import default_tools
from runtime.packs import PACKS, run_pack
from runtime.pipeline import run_task
from runtime.tokenomics import run_cached_script
from runtime.plugins import PluginRegistry, detect_local_mcp_configs, select_tools_for_task
from runtime.providers import ClaudeCodeProvider, OpenAICompatibleProvider, detect_backends, provider_from_env
from sandbox.runner import SandboxRunner
from telemetry.otel import Tracer, analyze_traces, default_trace_path, load_spans
from telemetry.inspect import diff_traces, find_trace, group_traces, to_otlp, tree_lines
from telemetry.replay import replay_trace


def _read_saved(path: Path) -> dict[str, str]:
    """Read settings saved by setup without executing the file."""
    if not path.is_file() or path.is_symlink():
        return {}
    values: dict[str, str] = {}
    slash = chr(92)
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            inner = value[1:-1]
            decoded = []
            i = 0
            while i < len(inner):
                if inner[i] == slash and i + 1 < len(inner) and inner[i + 1] in (slash, value[0]):
                    i += 1
                decoded.append(inner[i])
                i += 1
            value = "".join(decoded)
        values[key] = value
    return values


def _cli_provider(provider_name: str | None, model: str | None, tier: int):
    """Prefer environment variables, then settings saved by the setup wizard."""
    choice = (provider_name or os.environ.get("CADRE_PROVIDER") or "auto").lower()
    if choice == "offline":
        return provider_from_env(provider_name="offline", model=model, tier=tier)

    configured = any(os.environ.get(k, "").strip() for k in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "NVIDIA_API_KEY", "OPENROUTER_API_KEY",
        "OLLAMA_API_BASE", "CADRE_API_BASE",
    ))
    use_saved = choice in ("auto", "openai") and (
        not configured or (choice == "openai" and not os.environ.get("OPENAI_API_KEY", "").strip())
    )
    if use_saved:
        saved_openai = _read_saved(ROOT / "klaus" / ".env").get("OPENAI_API_KEY", "").strip()
        if saved_openai:
            return OpenAICompatibleProvider(
                base_url=os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1"),
                model=model or os.environ.get("OPENAI_MODEL", "gpt-4o" if tier >= 2 else "gpt-4o-mini"),
                api_key=saved_openai,
                name="openai",
            )
        if choice == "auto":
            saved = _read_saved(ROOT / "dume" / ".env")
            base = saved.get("DUME_BASE_URL", "").strip()
            saved_model = saved.get("DUME_MODEL", "").strip()
            key = saved.get("DUME_API_KEY", "").strip()
            if base:
                parsed = urllib.parse.urlsplit(base)
                if not (parsed.scheme == "https" or
                        (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"))):
                    raise ValueError("Saved model endpoint must use HTTPS (HTTP is allowed only for localhost).")
                if parsed.hostname == "integrate.api.nvidia.com":
                    saved_model = saved_model or "nvidia/nemotron-3.5-super-vl-120b-a12b"
                if not saved_model:
                    raise ValueError("Saved model endpoint has no model name. Run ./setup.sh again.")
                return OpenAICompatibleProvider(
                    base_url=base, model=model or saved_model, api_key=key,
                    name="nvidia" if parsed.hostname == "integrate.api.nvidia.com" else "openai-compatible",
                )
    return provider_from_env(provider_name=provider_name, model=model, tier=tier)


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
    use_cache: bool = True,
    max_task_tokens: int = 12000,
) -> dict:
    tracer = Tracer(trace_file=trace_file)
    with tracer.span("frontend.cli", {"cli.origin": origin}):
        decision = route(goal, origin=origin, force_tier=force_tier)
        provider = escalation = None
        if not (decision.tier == TIER_0_DETERMINISTIC and decision.handler):
            provider, escalation = _backends(provider_name, model, decision.tier)
        return run_task(goal, provider=provider, escalation=escalation, origin=origin, force_tier=force_tier,
                        workspace=workspace or ROOT, tracer=tracer,
                         use_cache=use_cache and not os.environ.get("CADRE_NO_CACHE"),
                        max_budget_usd=max_budget_usd, max_task_tokens=max_task_tokens)


def _backends(provider_name: str | None, model: str | None, tier: int, found: dict | None = None):
    """(model that answers first, model to escalate to or None)."""
    choice = (provider_name or os.environ.get("CADRE_PROVIDER") or "auto").lower()
    if choice in ("claude", "claude-code"):
        return ClaudeCodeProvider(model or ("sonnet" if tier >= 2 else "haiku")), None
    primary = _cli_provider(provider_name, model, tier)
    if choice != "auto":
        return primary, None
    offline = primary.name == "offline"
    found = found or detect_backends(probe_local=offline)
    if offline and found["cheap"]:
        primary, offline = found["cheap"], False
    claude = ClaudeCodeProvider("sonnet") if found["claude"] else None
    if claude and tier >= 2:
        return claude, None
    if claude and offline:
        return ClaudeCodeProvider("haiku"), claude
    if claude:
        return primary, claude
    if primary.name != "anthropic" and os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return primary, provider_from_env("anthropic", tier=2)
    return primary, None


def _cmd_console(args: argparse.Namespace) -> int:
    bus = Bus(Path(args.bus_dir) if args.bus_dir else None)
    offline = os.environ.get("CADRE_PROVIDER", "").lower() == "offline"
    found = {"cheap": None, "claude": False} if offline else detect_backends()
    if not offline and found["cheap"] is None:
        saved = _cli_provider(None, None, 1)
        found["cheap"] = None if saved.name == "offline" else saved

    def execute(goal: str) -> dict:
        trace = Path(args.trace_file) if args.trace_file else None
        return _execute_goal(goal, trace_file=trace)

    return run_console(bus, execute, found)


def _cmd_script(args: argparse.Namespace) -> int:
    command = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    if not command:
        raise ValueError("give a command to run, for example: ./cadre script --input data.csv -- python3 report.py")
    res = run_cached_script(command, args.input, cwd=Path.cwd())
    print(res["output"])
    print(f"[{'cache hit' if res['cache_hit'] else 'ran'} | 0 model tokens | exit {res['exit_code']}]", file=sys.stderr)
    return res["exit_code"]


def _cmd_bench(args: argparse.Namespace) -> int:
    report = run_benchmark()
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 0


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

    print("Cadre conversation (type 'exit' or 'quit' to leave)")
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

    if args.tier is None and not is_tainted(args.origin):
        match = learned.Store().match(goal)
        if match:
            return _replay_learned(args, match[0], match[1])

    res = _execute_goal(
        goal,
        origin=args.origin,
        provider_name=args.provider,
        model=args.model,
        force_tier=args.tier,
        max_budget_usd=args.budget,
        use_cache=not args.no_cache,
        max_task_tokens=args.max_tokens,
        trace_file=Path(args.trace_file) if args.trace_file else None,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"[{res['status']}] tier={res['tier']} worker={res['worker']} tokens={res['tokens']} saved=~{res['tokens_saved']} cost=${res['cost_usd']:.4f} trace={res['trace_id'][:8]}")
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
            sv = stats["savings"]
            print(f"Tasks: {sv['tasks']} | used {sv['tokens_used']} tok | saved ~{sv['tokens_saved']} tok | cache hits {sv['cache_hits']} | escalations {sv['escalations']}")
            tok = stats["tokens"]
            print(f"Tokens: {tok['total']} total ({tok['prompt']} prompt, {tok['completion']} completion, {tok['cached']} cached, {tok['cache_hit_rate']*100:.1f}% hit)")
            print(f"Cost: ${stats['total_cost_usd']:.6f} | Tiers: {stats['tier_counts']} | Karen: {stats['karen_decisions']}")
            if stats["bloat_warnings"]:
                print(f"Prompt-bloat warnings: {len(stats['bloat_warnings'])}")
                for w in stats["bloat_warnings"]:
                    print(f"  - trace {w['trace_id'][:8]} ({w['model']}): {w['prompt_tokens']} prompt / {w['completion_tokens']} completion (ratio {w['prompt_to_completion_ratio']}x)")
        return 0

    if args.trace_cmd == "list":
        traces = list(group_traces(load_spans(tpath)).items())[-args.limit:]
        rows = [{"trace_id": tid, "spans": len(sp), "root": sp[0]["name"],
                 "tokens": analyze_traces(sp)["tokens"]["total"]} for tid, sp in traces]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                print(f"{r['trace_id'][:12]}  {r['root']:<18} {r['spans']:>3} spans  {r['tokens']:>7} tokens")
            if not rows:
                print("No traces yet. Try: ./cadre workflows run applications")
        return 0

    if args.trace_cmd == "show":
        spans = find_trace(load_spans(tpath), args.trace_id)
        print(json.dumps(spans, indent=2) if args.json else "\n".join(tree_lines(spans)))
        return 0

    if args.trace_cmd == "diff":
        spans = load_spans(tpath)
        lines = diff_traces(find_trace(spans, args.a), find_trace(spans, args.b))
        print(json.dumps(lines) if args.json else "\n".join(lines) or "No differences in steps, decisions or tokens.")
        return 0

    if args.trace_cmd == "export":
        spans = load_spans(tpath)
        body = json.dumps(to_otlp(find_trace(spans, args.trace_id) if args.trace_id else spans))
        if args.out:
            Path(args.out).write_text(body, encoding="utf-8")
        else:
            print(body)
        return 0

    if args.trace_cmd == "replay":
        if args.trace_id:
            args.trace_id = find_trace(load_spans(tpath), args.trace_id)[0]["trace_id"]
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


def _ask_owner(question: str) -> bool:
    """Karen's gate, asked on the terminal. No terminal, or anything but 'yes', means no."""
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"Karen: approve {question}? Type 'yes' to allow: ").strip().lower() == "yes"
    except (EOFError, KeyboardInterrupt):
        return False


def _params(pairs: list[str] | None) -> dict[str, str]:
    out = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep:
            raise ValueError("--param takes name=value")
        out[key] = value
    return out


def _print_browser(args: argparse.Namespace, res: learned.Result) -> int:
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        healed = f" | repaired step {', '.join(str(i + 1) for i in res.healed)}" if res.healed else ""
        print(f"[{res.status}] {res.workflow or '(not saved)'} | {res.tokens} model tokens "
              f"(${res.cost_usd:.4f}){healed} | trace {res.trace_id[:12]}")
        print(res.output)
    return 0 if res.status in ("done", "waiting-approval") else 1


def _replay_learned(args: argparse.Namespace, name: str, params: dict[str, str]) -> int:
    store = learned.Store()
    playbook = store.load(name)
    driver = learned.KlausDriver(playbook["domains"])
    provider = getattr(args, "provider", None)
    try:
        res = learned.replay(
            playbook, driver=driver, params=params, store=store, approve=_ask_owner,
            origin=getattr(args, "origin", "user"),
            tracer=Tracer(trace_file=Path(args.trace_file) if args.trace_file else None),
            provider_factory=None if provider == "offline" else
            lambda tier: _cli_provider(provider, getattr(args, "model", None), tier))
    finally:
        driver.close()
    return _print_browser(args, res)


def _cmd_learn(args: argparse.Namespace) -> int:
    prompt = " ".join(args.prompt).strip()
    match = learned.Store().match(prompt)
    if match and not args.again:
        print(f"Already learned as '{match[0]}'; replaying (use --again to relearn).", file=sys.stderr)
        return _replay_learned(args, match[0], {**match[1], **_params(args.param)})
    url = args.url or next(iter(re.findall(r"https?://[^\s\"']+", prompt)), None)
    domains = list(args.domain or [])
    if url:
        host = urllib.parse.urlsplit(url if "://" in url else "https://" + url).hostname
        domains = [host] + [d for d in domains if d != host]
    if not domains:
        domains = [d.strip() for d in os.environ.get("BROWSER_ALLOWED_DOMAINS", "").split(",") if d.strip()]
    if not domains:
        raise ValueError("Which site? Add --url https://... (or set BROWSER_ALLOWED_DOMAINS).")
    provider = _cli_provider(args.provider, args.model, 2)
    if provider.name == "offline":
        raise ValueError("Learning needs a model. Run ./setup.sh or export an API key.")
    driver = learned.KlausDriver(domains)
    try:
        res = learned.learn(
            prompt, driver=driver, provider=provider, domains=domains, start_url=url,
            origin=args.origin, name=args.name, approve=_ask_owner, store=learned.Store(),
            max_budget_usd=args.budget,
            tracer=Tracer(trace_file=Path(args.trace_file) if args.trace_file else None))
    finally:
        driver.close()
    return _print_browser(args, res)


def _cmd_ask(args: argparse.Namespace) -> int:
    """Bare ./cadre "<prompt>": learned workflow if one matches, else a normal run."""
    prompt = " ".join(args.prompt).strip()
    match = learned.Store().match(prompt)
    if match:
        return _replay_learned(args, match[0], match[1])
    print(f"No learned workflow matches. For a website task: ./cadre learn \"{prompt}\" --url https://...",
          file=sys.stderr)
    return _cmd_chat(args)


def _cmd_workflows(args: argparse.Namespace) -> int:
    if args.wf_cmd in (None, "list"):
        rows = [{"name": p.name, "summary": p.summary, "uses_model": bool(p.model_tier)} for p in PACKS.values()]
        rows += [{"name": r["name"], "summary": f"learned: {r['intent']} ({r['domain']})",
                  "uses_model": False} for r in learned.Store().index()]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                print(f"  {r['name']:<14} {r['summary']}")
        return 0
    if args.name not in PACKS:
        return _replay_learned(args, args.name, _params(args.param))
    tracer = Tracer(trace_file=Path(args.trace_file) if args.trace_file else None)
    res = run_pack(args.name, args.input, tracer=tracer,
                   provider_factory=lambda tier: _cli_provider(args.provider, args.model, tier))
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    if res["sample"]:
        print("(sample data; use --input to run on your own)\n")
    print(res["report"])
    if res["model_output"]:
        print(f"\nModel:\n{res['model_output']}")
    if res["note"]:
        print(f"\n{res['note']}")
    for v in res["karen"]:
        print(f"Karen: {v['decision'].upper()} {v['kind']} to {v['to']}: {v['why']}")
    print(f"\nModel tokens: {res['tokens']} (${res['cost_usd']:.4f}). Whole input is about "
          f"{res['input_tokens_estimate']} tokens; about {res['tokens_saved_estimate']} not sent (estimate).")
    print(f"Trace: ./cadre trace show {res['trace_id'][:12]}")
    return 0


def _cmd_home(args: argparse.Namespace) -> int:
    spans = load_spans(Path(args.trace_file) if args.trace_file else default_trace_path())
    print("Cadre\n\nRun one now (sample data, no API key):")
    for p in PACKS.values():
        print(f"  ./cadre workflows run {p.name:<14} {p.summary}")
    if not spans:
        print("\nNo runs yet. Each run records a trace you can inspect, diff and replay offline.")
        return 0
    stats = analyze_traces(spans)
    saved = sum(int((s.get("attributes") or {}).get("workflow.tokens_saved_estimate", 0)) for s in spans)
    print(f"\nSo far: {stats['trace_count']} runs, {stats['tokens']['total']} model tokens, "
          f"${stats['total_cost_usd']:.4f}, about {saved + stats['cache_tokens_saved']} tokens not sent (estimate)")
    print("Recent runs:")
    for tid, rows in list(group_traces(spans).items())[-5:]:
        attrs = rows[0].get("attributes") or {}
        label = attrs.get("workflow.name") or attrs.get("bus.task_id") or ""
        print(f"  {tid[:12]}  {rows[0]['name']} {label}")
    print("\n  ./cadre trace show     ./cadre trace replay     ./cadre --help")
    return 0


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
    parser = argparse.ArgumentParser(
        prog="./cadre",
        description="Run AI tasks on your computer with the model provider of your choice.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  ./cadre route "What is 17 * 23?"                 See how a task would be handled
  ./cadre run "What is 17 * 23?"                   Run a task
  ./cadre chat --provider offline "Triage: build failed"
  ./cadre chat                                    Start an interactive conversation
  ./cadre status                                  Show queued tasks and pending approvals
  ./cadre --json trace stats                      Show usage as JSON

Without an API key, Cadre runs offline: calculations and simple keyword-based
demo responses only. To connect a model, save an OpenAI key with ./setup.sh or
export one of OPENAI_API_KEY, ANTHROPIC_API_KEY, NVIDIA_API_KEY or
OPENROUTER_API_KEY. For a local model, set OLLAMA_API_BASE=http://localhost:11434/v1.
Use --provider offline to stay offline even when a key is configured.

Run ./cadre <command> --help for command options. Guide: MANUAL.md""",
    )
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--bus-dir", help="Use a different directory for the task queue")
    parser.add_argument("--trace-file", help="Use a different file for recording task history")
    sub = parser.add_subparsers(dest="command")

    p_chat = sub.add_parser("chat", help="Ask a question or start an interactive conversation")
    p_chat.add_argument("prompt", nargs="*", help="Question or request (omit for an interactive conversation)")
    p_chat.add_argument("--provider", help="Provider: auto|claude|nvidia|openai|anthropic|openrouter|ollama|offline")
    p_chat.add_argument("--model", help="Override model name")
    p_chat.add_argument("--origin", default="user", help="Where the request came from: user, web, email, or external (default: user)")
    p_chat.add_argument("--tier", type=int, choices=(0, 1, 2), help="Force routing tier")

    p_route = sub.add_parser("route", help="Show how a task would be handled, without running it")
    p_route.add_argument("goal", nargs="+")
    p_route.add_argument("--origin", default="user")
    p_route.add_argument("--tier", type=int, choices=(0, 1, 2))
    p_route.add_argument("--plugins-file", help="Path to plugins.json")

    p_run = sub.add_parser("run", help="Run a task using local tools or a configured AI model")
    p_run.add_argument("goal", nargs="+")
    p_run.add_argument("--provider", help="Provider: auto, openai, anthropic, nvidia, openrouter, ollama, or offline")
    p_run.add_argument("--model", help="Model override")
    p_run.add_argument("--origin", default="user")
    p_run.add_argument("--tier", type=int, choices=(0, 1, 2))
    p_run.add_argument("--budget", type=float, default=0.50, help="Stop before another model call once estimated cost reaches this USD amount (default: 0.50)")
    p_run.add_argument("--no-cache", action="store_true", help="Ask the model even if this exact task is cached")
    p_run.add_argument("--max-tokens", type=int, default=12000, help="Hard token cap for this task (default: 12000)")
    p_run.add_argument("--bus", action="store_true", help="Add the task to the queue instead of running it now")
    p_run.add_argument("--action", default="work", choices=("work", "email", "spend", "delete", "publish"))
    p_run.add_argument("--priority", default="normal", choices=("high", "normal", "low"))

    sub.add_parser("console", help="Interactive Task Bus Console (also what a bare ./cadre opens)")
    p_sc = sub.add_parser("script", help="Run a script once; replay its output while its inputs are unchanged")
    p_sc.add_argument("--input", action="append", default=[], help="File or directory the script reads (repeatable)")
    p_sc.add_argument("argv", nargs=argparse.REMAINDER, help="-- command and arguments")
    sub.add_parser("bench", help="Offline token benchmark against a naive client")

    sub.add_parser("status", help="Show queued tasks, pending approvals, isolation, and usage")

    p_app = sub.add_parser("approve", help="Record approval for a queued task awaiting your review")
    p_app.add_argument("task_id")
    p_app.add_argument("--note", default="approved by owner via CLI")

    p_den = sub.add_parser("deny", help="Deny a queued task awaiting your review")
    p_den.add_argument("task_id")
    p_den.add_argument("--note", default="denied by owner via CLI")

    p_tr = sub.add_parser("trace", help="Show usage or replay a previous run offline")
    tr_sub = p_tr.add_subparsers(dest="trace_cmd", required=True)
    p_ts = tr_sub.add_parser("stats", help="Show token usage, estimated cost, and safety decisions")
    p_ts.add_argument("--file", help="Path to traces.jsonl")
    p_trp = tr_sub.add_parser("replay", help="Replay a recorded run offline without calling a model")
    p_trp.add_argument("trace_id", nargs="?", help="Trace ID to replay (defaults to latest)")
    p_trp.add_argument("--file", help="Path to traces.jsonl")

    p_tl = tr_sub.add_parser("list", help="List recorded runs")
    p_tl.add_argument("--limit", type=int, default=20)
    p_tl.add_argument("--file", help="Path to traces.jsonl")
    p_tsh = tr_sub.add_parser("show", help="Print one run as a span tree")
    p_tsh.add_argument("trace_id", nargs="?", help="Trace ID or prefix (defaults to latest)")
    p_tsh.add_argument("--file", help="Path to traces.jsonl")
    p_td = tr_sub.add_parser("diff", help="Compare two runs' steps, decisions and tokens")
    p_td.add_argument("a")
    p_td.add_argument("b")
    p_td.add_argument("--file", help="Path to traces.jsonl")
    p_te = tr_sub.add_parser("export", help="Write OTLP/JSON for an OpenTelemetry collector")
    p_te.add_argument("trace_id", nargs="?")
    p_te.add_argument("--out", help="Output file (default: print)")
    p_te.add_argument("--file", help="Path to traces.jsonl")

    p_le = sub.add_parser("learn", help="Do a website task once with a model and save it as a workflow")
    p_le.add_argument("prompt", nargs="+", help="Quote a value to make it a parameter")
    p_le.add_argument("--url", help="Page to start on")
    p_le.add_argument("--domain", action="append", help="Extra allowed domain (repeatable)")
    p_le.add_argument("--name", help="Name for the saved workflow")
    p_le.add_argument("--again", action="store_true", help="Relearn even if a workflow matches")
    p_le.add_argument("--param", action="append", help="name=value for a replay (repeatable)")
    p_le.add_argument("--provider", help="Model provider")
    p_le.add_argument("--model", help="Model override")
    p_le.add_argument("--origin", default="user")
    p_le.add_argument("--budget", type=float, default=0.50, help="USD cap for learning (default: 0.50)")

    p_ask = sub.add_parser("ask", help="Replay a matching learned workflow, else answer with a model")
    p_ask.add_argument("prompt", nargs="+")
    p_ask.add_argument("--provider", help="Model provider")
    p_ask.add_argument("--model", help="Model override")
    p_ask.add_argument("--origin", default="user")
    p_ask.set_defaults(tier=None)

    p_wf = sub.add_parser("workflows", help="Ready-to-run and learned workflows")
    wf_sub = p_wf.add_subparsers(dest="wf_cmd")
    wf_sub.add_parser("list", help="List workflows")
    p_wfr = wf_sub.add_parser("run", help="Run a workflow (on sample data unless --input is given)")
    p_wfr.add_argument("name", help=f"{', '.join(PACKS)}, or a learned workflow")
    p_wfr.add_argument("--param", action="append", help="name=value for a learned workflow")
    p_wfr.add_argument("--input", type=Path, help="Your own file (pr-review also takes a repo folder)")
    p_wfr.add_argument("--provider", help="Provider for the optional model step (offline to skip)")
    p_wfr.add_argument("--model", help="Model override")

    p_pl = sub.add_parser("plugins", help="List and inspect integrations")
    pl_sub = p_pl.add_subparsers(dest="plugins_cmd", required=True)
    p_pl_list = pl_sub.add_parser("list", help="List declared plugins and tool counts")
    p_pl_list.add_argument("--file", help="Path to plugins.json")
    p_pl_list.add_argument("--all", action="store_true", help="Include disabled plugins")
    p_pl_det = pl_sub.add_parser("detect", help="Find integration names in local MCP configuration files")
    p_pl_det.add_argument("--paths", nargs="*", help="Optional explicit config paths to scan")
    p_pl_match = pl_sub.add_parser("match", help="Show which integrations match a task")
    p_pl_match.add_argument("task", nargs="+")
    p_pl_match.add_argument("--file", help="Path to plugins.json")
    p_pl_match.add_argument("--max-tools", type=int, default=3)

    p_sb = sub.add_parser("sandbox", help="Check container isolation")
    sb_sub = p_sb.add_subparsers(dest="sandbox_cmd", required=True)
    sb_sub.add_parser("check", help="Check Docker or Podman availability and isolation settings")

    return parser


def _as_ask(parser: argparse.ArgumentParser, argv: list[str]) -> list[str]:
    """Treat ./cadre "some sentence" as ./cadre ask. A single unknown word stays an error."""
    commands = next(a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in ("--bus-dir", "--trace-file") else 1
    if i < len(argv) and argv[i] not in commands and " " in argv[i].strip():
        return argv[:i] + ["ask"] + argv[i:]
    return argv


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(_as_ask(parser, argv))
    try:
        if args.command is None:
            _cmd_home(args)
            print()
            return _cmd_console(args)
        if args.command == "console":
            return _cmd_console(args)
        if args.command == "script":
            return _cmd_script(args)
        if args.command == "bench":
            return _cmd_bench(args)
        if args.command == "learn":
            return _cmd_learn(args)
        if args.command == "ask":
            return _cmd_ask(args)
        if args.command == "workflows":
            return _cmd_workflows(args)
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
    except urllib.error.HTTPError as exc:
        print(f"error: model provider returned HTTP {exc.code}. Check your API key, model name, and account access.", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"error: could not reach the model provider ({exc.reason}). Check your connection or use --provider offline.", file=sys.stderr)
        return 1
    except TimeoutError:
        print("error: the model provider timed out. Try again later.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
