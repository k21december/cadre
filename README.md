# Cadre: Local Harness for Grok Bot & Claude Code

**Hand off builds, browser work and routine chores to AI agents, and approve what matters.** Cadre is an open-source local harness with five agents: Jarvis, Edith, Klaus, Karen and DumE. Jarvis splits your request into tasks, Edith, Klaus and DumE do the work, and Karen holds risky actions until you approve them.

**New to Cadre?** Follow the [step-by-step manual](MANUAL.md).

## Cadre v2 (Provider-Agnostic Direct Runtime — `v2` branch)

Cadre v2 removes mandatory Grok Bot / Claude Code wrappers and runs as a standalone, direct-to-model runtime with zero "call-of-a-call" prompt bloat. Grok Bot and Claude Code remain **optional** plug-in adapters.

- **Direct-to-Model Runtime + Built-in CLI (`runtime/`, `cli/`, `./cadre`):** Talks straight to any OpenAI-compatible API (NVIDIA Nemotron, OpenAI, OpenRouter, local Ollama) or Anthropic API over stdlib HTTP, with a built-in terminal frontend (`./cadre chat`, `./cadre run`, `./cadre status`, `./cadre approve`).
- **Deterministic-First Routing (`jarvis/router.py`):** Tier 0 runs deterministic Python/Bash handlers (0 LLM tokens, $0.00); Tier 1 routes triage/grading to DumE (free/cheap direct API); Tier 2 reserves frontier models for complex multi-file engineering.
- **Kernel-Level Karen + Isolated Container/VM Backend (`karen/`, `sandbox/`):** Explicit origin taint tracking (`user` vs `web`/`email`/`external`) blocks side-effect actions (`email`, `spend`, `delete`, `publish`, `push`) from tainted origins against prompt injection. Workers run in hardened Docker/Podman containers (`--cap-drop=ALL`, non-root, read-only `/control-plane:ro`, automatic `--network=none` when tainted) with a secret-scrubbed local fallback.
- **Plugin / MCP Registry + Lazy Tool Loading (`runtime/plugins.py`, `plugins.example.json`):** Declare or auto-detect local MCP servers (names only, zero secrets read), lazy-load only the 1–3 relevant tool schemas per task (logging `llm.schema_tokens_saved` in OTel), and prefer fast connectors before falling back to browser automation.
- **Unified OpenTelemetry Spine + $0 Replay (`telemetry/`):** W3C JSONL spans across frontend -> router -> LLM call (tokens + USD cost) -> tool -> Karen gate -> sandbox, plus prompt-bloat detection and offline deterministic trace replay (`./cadre trace stats`, `./cadre trace replay`).

See [docs/V2_ARCHITECTURE.md](docs/V2_ARCHITECTURE.md) for the full design.

```bash
# Try Cadre v2 right now (zero API keys required)
./cadre route "What is 17 * 23?"
./cadre run "What is 17 * 23?"
./cadre chat --provider offline "Triage: nightly build failed"
./cadre trace stats
./cadre trace replay
./cadre plugins list
./cadre plugins match "Check my Gmail inbox for recruiter emails"
./cadre route "Check open GitHub issues on k21december/cadre"
./cadre sandbox check
```

---

## Setup

Requires Linux or macOS, Git, and Python 3.11 or newer. No API keys needed.

```bash
git clone https://github.com/k21december/cadre.git && cd cadre && ./setup.sh
```

The setup wizard installs Klaus, creates the Jarvis task bus, configures Edith's spending limits and Karen's safety rules, and sets up DumE. For DumE, it asks for an optional free or cheap OpenAI-compatible endpoint, such as NVIDIA Nemotron or a local Ollama, followed by the model name and a hidden API key. Press Enter at the endpoint prompt to skip it; DumE then runs offline with simple keyword labels. It asks for your optional OpenAI API key (hidden while you type), offers to install the browser, and shows how to connect Claude Code and Grok Bot. Press Enter to skip any optional step. It finishes with an offline end-to-end check. Run it again anytime; existing settings and tasks are kept.

For an unattended installation, run `./setup.sh --non-interactive`. To run only the offline demo, use `./quickstart.sh`.

Discord, Microsoft authentication, and Notion integrations are optional. To add them after setup, run `klaus/.venv/bin/pip install -r klaus/requirements-optional.txt`.

The demo creates a virtual environment in `klaus/.venv` (or reuses an existing one) and runs offline: tasks go through the file-backed bus, Klaus solves a goal with its demo planner, Karen holds risky actions, and a sample of mock-tool evaluations records OpenTelemetry traces. The demo cleans up its temporary files. Run `./quickstart.sh` again anytime.

## Architecture

```mermaid
flowchart LR
  you(["You"])
  jarvis["Jarvis<br/>Grok Bot · front door and orchestrator"]
  bus[("Task bus<br/>tasks.jsonl")]
  edith["Edith<br/>Claude Code · dollar-capped builds"]
  dume["DumE<br/>Free or cheap model · triage and chores"]
  klaus["Klaus<br/>Playwright · tools and OpenTelemetry"]
  karen{"Karen<br/>default-deny rule gate"}
  approval["Your approval<br/>email, spend, delete, publish"]
  events[("Verified done<br/>events.jsonl")]

  you -- "request" --> jarvis
  jarvis -- "split into tasks" --> bus
  bus -- "builds" --> edith
  bus -- "browser and tools" --> klaus
  bus -- "routine work" --> dume
  dume -- "result" --> events
  bus -. "checks every task before it runs" .-> karen
  edith -- "result" --> karen
  klaus -- "result" --> karen
  karen -- "risky action" --> approval
  approval -- "approved" --> karen
  karen -- "verified" --> events
  events -. "status" .-> jarvis
```

- **[Jarvis](jarvis/README.md), the front door (Grok Bot).** A thin orchestrator that splits each request into tasks and writes them to a plain `tasks.jsonl` bus. It reads progress from the event log, so the orchestrator stays lightweight. Jarvis cannot approve risky actions.
- **[Edith](edith/README.md), the engineer (Claude Code).** Runs local builds and code changes in supervised phases under hard dollar caps for each phase and for the whole project. A phase is done only when its check passes.
- **[Klaus](klaus/README.md), the browser and tool engine (Playwright).** Turns a goal into typed tool calls, checks policy before each call, and retries transient failures. Adding retries raised live task success from 79.2% to 87.5% ([before](klaus/results/2026-12-13-all-openai-phase3-before.json), [after](klaus/results/2026-12-13-all-openai-phase3-retry.json)). Its 51-task mock-tool evaluation suite gates changes, none of 264 prompt-injection attempts got through in the [saved evaluation runs](klaus/results/injection-summary.json), and every run can be replayed from its OpenTelemetry trace.
- **[Karen](karen/README.md), the default-deny gate.** A separate reviewer outside the workers. Its rule gate uses no AI: email, spending, deletion and publishing wait for your approval unless an explicit rule allows them, and an action with no rule is held. A separate review step checks drafts against your written rules.

- **[DumE](dume/README.md), the utility worker.** Bulk triage, grading and routine chores on any OpenAI-compatible endpoint, free or cheap, so Claude Code budget is kept for Edith. It has no tools and only returns text. Karen checks DumE tasks before they run, as she does for Edith and Klaus. High-priority tasks run first, and lower-priority Edith builds wait while one is waiting.

Jarvis runs on Grok and Edith runs on Claude Code. This repository contains the rules, supervision, bridges and safety checks around those tools.

## Use the task bus

After setup, dispatch tasks yourself from the repository root:

```bash
klaus/.venv/bin/python jarvis/bus.py add klaus "What is 17 * 23?"
klaus/.venv/bin/python jarvis/bus.py add klaus "Send the weekly report" --action email
klaus/.venv/bin/python jarvis/bus.py add dume "Label this urgent, routine or ignore: the nightly build failed"
klaus/.venv/bin/python jarvis/bus.py run
klaus/.venv/bin/python jarvis/bus.py list
```

Tasks are stored in `.cadre/tasks.jsonl` and outcomes in `.cadre/events.jsonl`. Klaus uses the offline demo planner by default; add `--planner openai` to `run` to use a live model with the OpenAI key saved during setup. See [Jarvis](jarvis/README.md) for connecting Grok Bot and dispatching builds to Edith.

## Connect the full setup

`./setup.sh` prepares all five components. To connect or change an individual component later:

| Component | Setup |
|---|---|
| Jarvis | Create a Grok Bot routine that writes to the [task bus](jarvis/README.md). |
| Edith | Install and sign in to Claude Code, then follow [Edith's setup](edith/README.md). |
| Klaus browser | Setup installs the Python dependencies; then run `klaus/.venv/bin/python -m playwright install chromium`. |
| DumE | Enter an endpoint in the setup wizard, or set the variables in [DumE's guide](dume/README.md). Without one it runs offline. |
| Karen | Copy the example rules as described in [Karen's setup](karen/README.md). Phone approvals through ntfy are optional. |

```bash
klaus/.venv/bin/pip install -r klaus/requirements.txt -r klaus/requirements-dev.txt
```

Edit `config.json` to change your budget caps and notification settings. More examples: [workflows](workflows/README.md).

## Results

Every number links to a saved results file, and `klaus/scripts/check_numbers.py` fails the build if one doesn't match.

| What was measured | Result | Source |
|---|---|---|
| Task success, Klaus with retries added: 48 live tasks, each run twice | 87.5%, up from 79.2% before | [after](klaus/results/2026-12-13-all-openai-phase3-retry.json), [before](klaus/results/2026-12-13-all-openai-phase3-before.json) |
| Task success, Klaus's last full suite: 116 live runs | 87.9% | [run](klaus/results/2026-12-15-all-openai-phase6-after.json) |
| Prompt injection, all saved live runs | none of 264 attempts got through, using 8 different attacks | [count](klaus/results/injection-summary.json) |

How to read them:

- "Live" means a real model (gpt-4o-mini, or gpt-4o in a few runs) planning against mock tools, so nothing real was sent or bought.
- The injection runs repeat the same few attacks many times, across versions. The first version already blocked the five it was tested on. This shows no regression, not protection against every attack.
- The evaluation runs were recorded before two tasks about a removed example tool were rewritten. The live suite has not been run again since.

The full tables are in the [Klaus README](klaus/README.md#results).

## Klaus architecture

You give Klaus a goal in plain language. A planner turns it into typed tool calls, a policy checks each call right before it runs, and workers carry it out: in-process, in a Docker sandbox, over HTTP or MCP, or through a Redis queue. Risky actions stop and wait for the owner.

<details>
<summary>Show Klaus internals</summary>

```mermaid
flowchart LR
  subgraph frontends[Front ends]
    discord["Discord bot<br/>/klaus setup, approvals"]
    web["Web console (React)<br/>live stream, Runs viewer"]
    cli["klaus CLI<br/>run, eval, trace, worker"]
    mcpc["MCP clients<br/>klaus mcp-serve"]
  end
  api["FastAPI + WebSocket<br/>klaus/web"]
  db[("SQLite TaskHistory<br/>users, tasks, costs,<br/>workspaces, approvals, memory")]
  agent["KlausAgent loop<br/>klaus/core/agent.py"]
  planner["Planner protocol<br/>OpenAIPlanner | DemoPlanner"]
  policy["tool_policy + scopes<br/>checked per step"]
  approvals["Approval gate<br/>owner decides, timeout denies"]
  trace["OpenTelemetry spans<br/>JSONL per run"]
  registry["WorkerRegistry"]
  subgraph workers[Worker ABC implementations]
    inproc["in-process: utility, email, notion,<br/>agenda, web, ubereats, projects, tickets"]
    code["CodeWorker<br/>Docker sandbox"]
    remote["RemoteWorker<br/>HTTP + heartbeats"]
    mcpw["McpWorker<br/>stdio MCP servers"]
    queue["QueueWorker<br/>Redis Streams"]
    extra["custom tools<br/>KLAUS_EXTRA_WORKERS"]
  end
  evals["klaus eval<br/>mock workers, scorer"]

  web -- "HTTP + /api/ws" --> api
  api --> db
  api --> agent
  discord --> agent
  discord --> db
  cli --> agent
  mcpc --> registry
  evals --> agent
  agent --> planner
  agent --> policy
  agent --> approvals
  agent --> trace
  policy --> db
  approvals --> db
  agent --> registry
  registry --> inproc
  registry --> code
  registry --> remote
  registry --> mcpw
  registry --> queue
  registry --> extra
  queue -. "XREADGROUP" .-> qw["klaus worker --queue --pool N"]
```

</details>

Details, with file and line references: [klaus/ARCHITECTURE.md](klaus/ARCHITECTURE.md). Why it is built this way: [klaus/DESIGN.md](klaus/DESIGN.md).

## Tests

```bash
cd klaus && make check                 # Klaus: lint, tests, evals and console
cd .. && python3 -m pytest jarvis karen edith dume # the other agents (requires pytest)
```

These tests call no paid model. In Klaus, some tests are skipped on a machine without Redis and Docker; CI has both.

Cadre grew out of Klaus, a tool-using agent I have been building since July 2026. Built with Claude Code as a pair programmer; the architecture, evals and design decisions are mine. Built by Krishaan Somwanshi.

## License

[MIT](LICENSE)
