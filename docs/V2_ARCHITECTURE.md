# Cadre v2 Architecture

Cadre v2 turns Cadre from an orchestrator around external agent CLIs into a standalone, provider-agnostic agent runtime with zero mandatory wrapper overhead.

## Why v2?

Wrapping one agent CLI inside another ("a call of a call") stacks hidden system prompts, inflates token usage, and locks the system to specific vendors. Cadre v2 replaces mandatory wrappers with four composable pillars:

```
┌──────────────────────────────────────────────────────────────────────┐
│  Frontend: Built-in CLI (./cadre)  |  Optional: Grok Bot / Webhooks  │
└──────────────────────────────────┬───────────────────────────────────┘
                                   │ OTel trace_id starts here
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│  Deterministic-First Router (jarvis/router.py)                       │
│   ├─ Tier 0: Plain Python/Bash handlers (0 LLM tokens, $0.00)        │
│   ├─ Tier 1: DumE — cheap/free direct API (NVIDIA / Ollama / mini)   │
│   └─ Tier 2: Edith — frontier direct API (or optional Claude Code)   │
└──────────────────────────────────┬───────────────────────────────────┘
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│  Direct-to-Model Runtime (runtime/providers.py + direct_agent.py)    │
│   • Direct HTTP to OpenAI-compatible APIs or Anthropic Messages API  │
│   • Minimal system prompt, hard per-run USD spend cap                │
│   • Every tool call gated by Karen before execution                  │
└──────────────┬───────────────────────────────────────┬───────────────┘
               ▼                                       ▼
┌─────────────────────────────────┐     ┌──────────────────────────────┐
│  Karen Safety Gate (karen/)     │     │  Isolated Backend (sandbox/) │
│  • Code-level default-deny      │     │  • Docker/Podman non-root    │
│  • Origin taint tracking        │     │  • --cap-drop=ALL, ro rootfs │
│    (user vs web/email/external) │     │  • /control-plane:ro         │
│  • Prompt-injection defense     │     │  • --network=none if tainted │
└──────────────┬──────────────────┘     └──────────────┬───────────────┘
               └───────────────────┬───────────────────┘
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│  Unified OpenTelemetry Spine + $0 Replay (telemetry/)                │
│   • W3C trace_id / span_id exported to .cadre/traces.jsonl           │
│   • Per-call token/cache/USD attribution + prompt-bloat detection    │
│   • Offline deterministic trace replayer (cadre trace replay)        │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Pillar 1: Direct-to-Model Runtime + Built-in CLI (`runtime/`, `cli/`)

- **`runtime/providers.py`**: Pure-Python stdlib HTTP clients (`OpenAICompatibleProvider` for NVIDIA NIM/Nemotron, OpenAI, OpenRouter, local Ollama; `AnthropicProvider` for `/v1/messages`; `OfflineProvider` for zero-key runs; `MockProvider` for tests). HTTP redirects are refused so API keys never leak cross-host.
- **`runtime/direct_agent.py`**: Compact tool-calling loop with a 2-sentence system prompt, workspace-scoped read-only default tools, hard `max_budget_usd` and `max_steps` caps, and mandatory Karen gating before every tool execution.
- **Optional adapters**: `ClaudeCodeAdapter` and `GrokBotAdapter` remain available as opt-in plug-ins, never requirements.
- **`./cadre` (`cli/cadre_cli.py`)**: Built-in terminal frontend supporting one-shot and interactive `chat`, `route`, `run`, `status`, `approve` / `deny`, `trace stats` / `trace replay`, and `sandbox check`.

## Pillar 2: Deterministic-First Routing (`jarvis/router.py`)

Every task is classified before any model is called:

| Tier | Worker | Cost | Handles |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `deterministic` | **0 tokens / $0.00** | Arithmetic, JSON validation, git status, directory listing, word counts, UTC timestamps |
| **Tier 1** | `dume` | Free / cheap direct API | Triage, classification, grading, summarization, extraction, general Q&A |
| **Tier 2** | `edith` | Frontier direct API | Multi-file engineering, architecture, refactoring, building new services with tests |

Each decision emits a `router.route` OTel span recording the tier, explanation, estimated tokens/cost, and origin taint status.

## Pillar 3: Application-Level Karen + Isolated Container/VM Backend (`karen/`, `sandbox/`)

### Origin Taint Tracking (`karen/karen_gate.py`)
- **Trusted origins**: `user`, `owner`, `cli`.
- **Tainted origins (default-deny)**: `web`, `email`, `external`, `x`, `rss`, `webhook`, `untrusted`, or any unknown/missing origin.
- **Propagation**: `propagate_taint(parent, child)` ensures once a workflow touches untrusted external content, every downstream task stays tainted.
- **Enforcement**: `decide_v2(action, origin=...)` unconditionally **blocks** side-effect actions (`email`, `spend`, `delete`, `publish`, `push`, `shell_write`, `network_write`, `trade`) from tainted origins — even if the action would otherwise fall within a spend cap or email window. This enforcement depends on callers marking external input with the correct origin.

### Container / VM Isolation (`sandbox/`)
- `sandbox/Dockerfile.worker`: Hardened Python 3.12-slim non-root worker (`UID 10001`).
- `sandbox/docker-compose.yml`: Runs backend workers with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `/control-plane:ro`, CPU/memory/PID limits, and an `offline`/`tainted` profile with `network_mode: "none"`.
- `sandbox/runner.py`: Auto-detects Docker or Podman, automatically forces `--network=none` for tainted origins, and gracefully falls back to a secret-scrubbed local subprocess (`mode="local-fallback"`, stripping `*KEY*`, `*TOKEN*`, `*SECRET*`, `*PASSWORD*`) when no container runtime is installed.

## Pillar 4: Unified OpenTelemetry Spine + $0 Offline Replay (`telemetry/`)

- **`telemetry/otel.py`**: W3C-compatible `Tracer` and `Span` exporting to `.cadre/traces.jsonl` (and mirroring to the OpenTelemetry Python SDK when installed). Instruments `frontend.cli`, `router.route`, `tier0.exec`, `agent.run`, `llm.call`, `tool.exec`, `karen.gate`, and `sandbox.exec`.
- **Prompt-bloat detection**: `analyze_traces()` tracks prompt/completion/cached tokens, cache hit rate, per-model USD cost, and flags calls with excessive prompt tokens or prompt-to-completion ratios.
- **`telemetry/replay.py`**: Replays any recorded trace offline for **$0** against mocked LLM/tool outputs while re-evaluating Karen's current policy gate and the router. Loosening a Karen gate (`block`/`ask` -> `approve`) is flagged as a hard **regression**.

## Plugin / MCP Registry + Lazy Tool-Schema Loading (`runtime/plugins.py`, `plugins.example.json`)

Stuffing every installed MCP server's tool schemas into every LLM call is one of the biggest sources of prompt bloat. Cadre v2 solves this with a declarative, secret-free plugin registry:

- **Declarative + Auto-Detected Registry**: Users declare installed connectors in `.cadre/plugins.json` (starting from `plugins.example.json`) or run `./cadre plugins detect` to discover MCP server **names only** from Claude Code / Cursor / `~/.config/cadre/plugins.json` without ever reading env vars, tokens, or personal data.
- **Lazy Tool-Schema Loading (`select_tools_for_task`)**: Before each LLM call, `DirectAgent` selects only the 1–3 tool schemas relevant to the prompt and logs `llm.tools_total`, `llm.tools_loaded`, and `llm.schema_tokens_saved` on every `llm.call` OTel span.
- **Connector-First Routing (`jarvis/router.py`)**: When a task matches a fast registered connector (`gmail`, `google-calendar`, `github`, `notion`, `firecrawl`, `google-drive`), the router prefers that connector over slow browser automation (`klaus`), falling back to `klaus` only when no connector matches.
- **Karen Gating Preserved**: Every plugin tool carries `action_kind` and `side_effect` metadata so Karen's taint-tracking gate still blocks tainted side-effect plugin calls.

## Current scope

- The direct command-line runtime runs on the host. Container isolation applies to commands executed through `SandboxRunner`. The local fallback removes secret environment variables but does not isolate the filesystem or network.
- The plugin registry describes integrations and selects relevant tool declarations. Declaring a plugin does not connect to an external service; executable behavior requires a registered tool handler. See [CONTRIBUTING.md](../CONTRIBUTING.md).
- Budget checks use estimated costs and stop before the next model call; a single call can exceed the remaining budget.
