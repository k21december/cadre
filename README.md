# Cadre: Grok Bot Local Harness (formerly Klaus)

Cadre is an **open-source local harness for Grok Bot & coding agents**. A thin orchestrator plans the work, local workers execute it, and a separate reviewer controls what can leave the system. It is built for Grok Bot + Claude Code and works with any orchestrator or worker that can read and write the task bus.

- **Dispatch.** [Jarvis](jarvis/README.md), running on Grok Bot, splits a request into tasks and writes them to a file-backed task bus, `tasks.jsonl`. It reads progress and results from the event log, keeping the orchestrator lightweight.
- **Local workers.** [Edith](edith/README.md) runs Claude Code for builds and code changes, [Klaus](klaus/README.md) handles browser automation with Playwright, [Cami](cami/README.md) provides voice control (median 610 ms in a [three-turn recording](cami/results/voice-3turn.json)), and scripts run routine jobs.
- **Out-of-band safety.** [Karen](karen/README.md) is a separate default-deny reviewer. A rule-based gate checks actions before they leave the system, and anything without an explicit rule waits for your approval. The underlying tool-execution policy blocked all 264 prompt-injection attempts in the [saved evaluation runs](klaus/results/injection-summary.json).
- **Evaluation and replay.** A 51-task evaluation suite uses mock tools to gate changes. Live-model success rose from 79.2% to 87.5% after adding retries ([before](klaus/results/2026-12-13-all-openai-phase3-before.json), [after](klaus/results/2026-12-13-all-openai-phase3-retry.json)). The repository has 576 tests, and OpenTelemetry traces let you replay each run in the React console.

I built it to run my own projects from a laptop or a phone. It grew out of Klaus, a tool-using agent I have been building since July 2026, which is now the engine at its core.

Built with Claude Code as a pair programmer; the architecture, evals and design decisions are mine. Built by Krishaan Somwanshi.

![Klaus console on a phone, a goal streamed step by step](klaus/results/screenshots/console-390.png)

## The whole system

```mermaid
flowchart TB
  you(["You<br/>phone or laptop"])
  jarvis["Jarvis: front door and orchestrator<br/>Grok bot, splits requests into tasks"]
  bus[("Task bus<br/>tasks.jsonl")]
  edith["Edith<br/>builds, code, email"]
  klaus["Klaus<br/>browser tasks"]
  cami["Cami<br/>voice and browsing"]
  scripts["Scripts<br/>routine jobs"]
  karen{"Karen<br/>checks every result<br/>against the task and the rules"}
  events[("Events<br/>events.jsonl and the HUD Now view")]
  out["Outside world<br/>email, money, publishing"]

  you -- "every request" --> jarvis
  jarvis -- "one task per worker" --> bus
  bus --> edith & klaus & cami & scripts
  edith & klaus & cami & scripts -- "result" --> karen
  edith & klaus & cami & scripts -. "progress" .-> events
  karen -- "fail: back with the reason" --> bus
  karen -- "unsure, or a risky action: your tap" --> you
  karen -- "allowed by the rules, or approved by you" --> out
  karen -- "pass: done" --> events
  events --> jarvis
  jarvis -- "final result" --> you
```

Cami is a worker today. Her routing code is still in [cami/](cami/README.md), so she can become the front door later without changing the workers, the bus or Karen.

## The agents

Two of them run on someone else's model product. **Edith runs on Claude Code and Jarvis runs on Grok.** Their folders hold my code around those tools: the rules, supervision, bridges and safety checks. They contain no Claude Code or Grok code.

### Klaus, the engine: [klaus/](klaus/README.md)

You give Klaus a goal in plain language. A planner turns it into typed tool calls, a policy checks each call right before it runs, and workers carry it out: in-process, in a Docker sandbox, over HTTP or MCP, or through a Redis queue. Risky actions stop and wait for the owner. Every step is traced, and an evaluation suite measures each change.

**Hands work to:** you, for approvals. **Gets work from:** the console, Discord, the command line, and Cami, who drives her browser with Klaus's browser worker.

### Cami, the assistant: [cami/](cami/README.md)

Cami handles voice and simple browsing. Plain rules handle most requests for free: opening a site, reporting on a project, estimating a cost. She can also route work to the other agents, which is how she could become the front door later. Anything that would send, delete or buy something waits for your tap.

**Hands work to:** Edith (build and fix), Karen (questions about what's going on), Jarvis (his own routines and searches on X), Klaus (the browser). **Gets work from:** Jarvis over the task bus, and the HUD.

### Karen, the reviewer: [karen/](karen/README.md)

Karen has a rule gate with no AI in front of everything that leaves the system, and a review step that reads drafts against written rules. She approves, fixes, drops, or asks you one short question, and remembers the answer.

**Hands work to:** you (approvals and questions) and Edith (a specific fix for a paused build). **Gets work from:** every agent. She also keeps the task board.

### Edith, the engineer: [edith/](edith/README.md)

Edith is Claude Code on an always-on Linux box, with my setup around it: standing instructions, a hand-off file between sessions, a supervisor that runs long builds in phases under a dollar cap, and scripts that restart everything after a crash. A phase counts as done only when its check passes.

**Hands work to:** Karen, when a build pauses or is ready to push. **Gets work from:** Jarvis over the task bus, and you.

### Jarvis, the front door: [jarvis/](jarvis/README.md)

Jarvis is a Grok bot in the cloud that I can text. He splits each request into tasks, puts them on the task bus for the right worker, reads the events, and tells me the result. He can't approve anything: risky actions wait for my tap, and a task that came from a web page, a post or an email can never lead to sending or spending.

**Hands work to:** Edith, Klaus, Cami and the scripts, over the task bus. **Gets work from:** you.

### Also here

- [hud/](hud/README.md): the dashboard. What each agent is doing, what waits on you, approvals, and the voice client.
- [workflows/](workflows/README.md): three example workflows, with the exact commands.

## Results

Every number links to a saved results file, and `klaus/scripts/check_numbers.py` fails the build if one doesn't match.

| What was measured | Result | Source |
|---|---|---|
| Task success, Klaus with retries added: 48 live tasks, each run twice | 87.5%, up from 79.2% before | [after](klaus/results/2026-12-13-all-openai-phase3-retry.json), [before](klaus/results/2026-12-13-all-openai-phase3-before.json) |
| Task success, Klaus's last full suite: 116 live runs | 87.9% | [run](klaus/results/2026-12-15-all-openai-phase6-after.json) |
| Prompt injection, all saved live runs | none of 264 attempts got through, using 8 different attacks | [count](klaus/results/injection-summary.json) |
| Voice, end of speech to first audio | median 610 ms over 3 recorded turns | [session](cami/results/voice-3turn.json) |

How to read them:

- "Live" means a real model (gpt-4o-mini, or gpt-4o in a few runs) planning against mock tools, so nothing real was sent or bought.
- The injection runs repeat the same few attacks many times, across versions. The first version already blocked the five it was tested on. This shows no regression, not protection against every attack.
- The voice figure comes from one short session with a simulated microphone, and leaves out the 400 ms of silence the server waits for before it answers ([session](cami/results/voice-3turn.json)). Treat it as a first look.
- The evaluation runs were recorded before two tasks about a removed example tool were rewritten. The live suite has not been run again since.

The full tables are in the [Klaus README](klaus/README.md#results).

## Klaus architecture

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

Details, with file and line references: [klaus/ARCHITECTURE.md](klaus/ARCHITECTURE.md). Why it is built this way: [klaus/DESIGN.md](klaus/DESIGN.md).

## Try it

Klaus runs on its own, with no keys:

```
cd klaus
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -e .
.venv/bin/klaus run "What is 17 * 23?" --planner demo
```

The other agents are the setup I run on one Linux box. Their code, tests and example settings are here, but you need your own Claude Code login, and for some parts Tailscale, an ntfy topic or a Grok bot. Each README says what works without them.

## Tests

- klaus, 262 tests: `cd klaus && make check`
- cami and jarvis, 172 tests: `cd cami && .venv/bin/python -m pytest tests ../jarvis`
- karen, 20 tests: `python3 -m pytest karen`
- edith, 6 tests: `python3 -m pytest edith`
- hud, 116 tests: `cd hud && npm test`

None of them call a paid model. In klaus, 20 are skipped on a machine without Redis and Docker; CI has both. In cami, 16 drive a real browser on a virtual screen and are left out of CI.
