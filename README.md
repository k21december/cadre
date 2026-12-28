# Cadre

**Run AI assistants on your own computer, with the model provider you choose.** Cadre connects directly to OpenAI, Anthropic, NVIDIA, OpenRouter, or a local model through Ollama. It handles simple tasks without calling a model, records usage, and checks tool actions before running them.

## Quick start

You need Linux or macOS (Windows users: [WSL](https://learn.microsoft.com/windows/wsl/install)), Git, and Python 3.11 or newer.

```bash
git clone https://github.com/k21december/cadre.git && cd cadre && ./setup.sh
```

Press **Enter** to skip the optional questions. Setup installs Cadre into its own Python environment and runs a free offline demo. Then try:

```bash
./cadre run "What is 17 * 23?"
./cadre chat --provider offline "Triage: the nightly build failed"
```

The first command calculates the answer locally. The second shows a simple offline demo response; connect an AI model for open-ended questions.

## Connect an AI model

Cadre works offline without any account or API key. Offline mode supports calculations, basic local checks, and keyword-based demo responses.

For live AI responses, choose **one** provider and run its commands in your terminal:

```bash
# OpenAI
export OPENAI_API_KEY="your-api-key"

# Anthropic
export ANTHROPIC_API_KEY="your-api-key"

# NVIDIA
export NVIDIA_API_KEY="your-api-key"

# OpenRouter
export OPENROUTER_API_KEY="your-api-key"

# Local Ollama (start Ollama and download a model first)
export OLLAMA_API_BASE="http://localhost:11434/v1"
export OLLAMA_MODEL="llama3.1"
```

Then start a conversation:

```bash
./cadre chat
```

You can also save an OpenAI key or a compatible model endpoint during `./setup.sh`; those settings stay in private local files. Environment variables take precedence over saved settings. Hosted providers may charge for usage and receive the content you send them. Add `--provider offline` to any `run` or `chat` command to force offline mode.

## Workflows you can run today

`./cadre` lists them. Each runs on fictional sample data with no API key; add `--input FILE` for your own.

| `./cadre workflows run ...` | Your input | Model used |
|---|---|---|
| `applications` | CSV: `company,role,status,applied_on,deadline,next_step` | none |
| `outreach` | CSV: `name,company,email,hook`. Drafts only, never sends | none |
| `pr-review` | a repo folder or `.diff` file | optional review |
| `study` | Markdown notes with `Term: definition` lines | optional questions |
| `posting-check` | a saved job page (`.html`). Treated as untrusted | none |
| `digest` | the applications CSV | none |

With a model connected, `pr-review` and `study` send a sliced copy of your file to that provider.
Lines that look like secrets are removed from diffs first, but the check is pattern-based, not a guarantee.
"Tokens not sent" is an estimate (about 4 characters per token) against pasting the whole input into a chat.

## Learned browser workflows

Do a website task once with a model. Repeats run from a saved playbook with no model.

```bash
./cadre learn 'find "blue lamp" in the catalog' --url https://shop.example.com
./cadre 'find "red chair" in the catalog'      # replay, 0 model tokens
./cadre workflows                               # list packs and learned workflows
```

- **Record.** Every verified browser step (URL pattern, ARIA and DOM selectors, parameter names, checks) is written to an OpenTelemetry trace, then compiled into `workflows/learned/*.json`, indexed by intent and domain.
- **Parameters.** Quote a value in the prompt, or let the model type a word from it. Typed values are never saved. Values that were not in the prompt are passed with `--param name=value`.
- **Repair.** If a site changes and a selector misses, only that step goes to a model (DumE's cheap tier first), and the playbook is re-saved if the run gets through.
- **Karen's gate (default-deny).** Only typing into a text field and following a plain link run on their own. Every button, checkbox, dropdown, script link, form submit, unlisted address, and any link with risky words stops there. Only typing `yes` at the terminal continues, and Klaus never completes a purchase. The check reads the live page on every run.

Limits: Klaus starts a fresh browser and never logs in, so pages behind a sign-in (food delivery accounts, course portals) do not work yet. Because every button is gated, a task that needs buttons asks on each replay. Links are followed by address, so their click handlers never run (some script-driven sites will not work). A site that changes data when a plain address is merely visited, under words not on the risky list, is not detected; neither is a text field that acts as you type through a GET request. To use an installed Chrome instead of Playwright's Chromium, set `BROWSER_CHANNEL=chrome`.

## Traces

Workflow runs, `./cadre run` and `chat`, and queued tasks write spans to `.cadre/traces.jsonl`
(local, git-ignored; it contains your prompts and tool output).

```bash
./cadre trace list                 # recorded runs
./cadre trace show [id]            # span tree: gate verdicts, router tier, tokens
./cadre trace diff <id> <id>       # what changed between two runs
./cadre trace replay [id]          # re-check gates and routing offline, no model calls
./cadre trace export --out t.json  # OTLP/JSON for an OpenTelemetry collector
```

Model calls made inside Klaus browser tasks and Edith builds are not in these spans yet.
An identical model request within 24 hours is answered from a local cache (`CADRE_NO_CACHE=1` turns it off for `run` and `chat`).

## Everyday commands

| Command | What it does |
|---|---|
| `./cadre run "Summarize: ..."` | Run a task and print the result |
| `./cadre route "What is 17 * 23?"` | Show how Cadre would handle a task without running it |
| `./cadre chat` | Start an interactive conversation |
| `./cadre run --budget 0.25 "Explain this project"` | Set an estimated spending limit for the run |
| `./cadre status` | Show queued tasks and tasks awaiting your review |
| `./cadre plugins list` | List declared integrations |
| `./cadre trace stats` | Show recorded token usage and estimated cost |
| `./cadre trace replay` | Replay the latest recorded run offline |
| `./cadre sandbox check` | Check whether Docker or Podman isolation is available |
| `./cadre --help` | Show all commands and options |

Put global options such as `--json` before the command: `./cadre --json run "What is 17 * 23?"`.

## How Cadre works

- **Simple tasks run locally.** Arithmetic and other supported checks run in Python without an AI call.
- **Other tasks go directly to your model.** Cadre sends routine requests to a lower-cost model and more complex requests to a more capable one, depending on the providers you configure.
- **Safety checks come before tool actions.** Karen, Cadre's built-in rule checker, holds sensitive actions such as sending email, spending money, deleting, or publishing. Requests marked as coming from web pages, email, or other external sources cannot perform those actions.
- **History stays on your computer.** Cadre records task history locally using OpenTelemetry. You can review usage and replay a run without calling a model.

Cadre includes named assistants for queued work: **Jarvis** organizes tasks, **Klaus** uses tools and a web browser, **DumE** sorts and summarizes text, **Edith** builds software, and **Karen** checks safety rules. The built-in `./cadre` command works on its own. Claude Code and Grok Bot are optional integrations for queued workflows.

See the [architecture overview](docs/V2_ARCHITECTURE.md) and [security policy](SECURITY.md) for details and limitations.

## Installation options

```bash
./setup.sh --non-interactive    # Install with safe defaults, without questions
./quickstart.sh                 # Run the offline demo only
```

If your Python is installed under a different name, run `PYTHON=python3.12 ./setup.sh`. If Python is missing or too old, setup prints installation instructions for macOS, Windows, and Linux.

Discord, Microsoft authentication, and Notion integrations for Klaus are optional:

```bash
klaus/.venv/bin/pip install -r klaus/requirements-optional.txt
```

To enable browser tasks:

```bash
klaus/.venv/bin/python -m playwright install chromium
```

Running setup again keeps your existing settings and tasks unless you replace them.

## Integrations

Cadre can list and match declared integrations, including Model Context Protocol (MCP) servers:

```bash
./cadre plugins list
./cadre plugins detect
./cadre plugins match "Check my Gmail inbox"
```

Without a custom configuration, these commands show the examples in [plugins.example.json](plugins.example.json). Copy that file to `.cadre/plugins.json` and edit it to describe your own integrations. Never put API keys in this file.

The plugin registry describes and selects integrations; it does not connect to those services by itself. To execute an integration, add a tool implementation as described in [CONTRIBUTING.md](CONTRIBUTING.md), or use [Klaus](klaus/README.md) for browser and MCP tools.

## Learn more

- [User manual](MANUAL.md): setup, providers, queued tasks, approvals, and troubleshooting.
- [Klaus](klaus/README.md): browser and tool automation.
- [Edith](edith/README.md): optional supervised software builds with Claude Code.
- [DumE](dume/README.md): queued sorting and routine text tasks.
- [Karen](karen/README.md): approval rules.
- [Jarvis](jarvis/README.md): task queue and optional Grok Bot connection.
- [Example workflows](workflows/README.md).

## Tests

```bash
klaus/.venv/bin/pip install -r klaus/requirements-dev.txt
(cd klaus && .venv/bin/python -m pytest -q)
klaus/.venv/bin/python -m pytest -q jarvis karen edith dume tests
```

These tests use offline or simulated models. See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development checks.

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

## License

[MIT](LICENSE). See also [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
