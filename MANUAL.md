# Cadre manual

This guide shows how to try Cadre and then use it for real work. You only need a terminal (the app where you type commands). Cadre works on its own through the `./cadre` command.

For queued work, Cadre has five assistants:

- **Jarvis** organizes requests into a to-do list.
- **Klaus** uses tools and a web browser to answer questions and do tasks.
- **Edith** builds software, with a spending limit. Queued Edith builds use the optional Claude Code integration.
- **DumE** sorts and summarizes text using a free or low-cost model.
- **Karen** checks fixed safety rules and holds sensitive actions for you.

## Task Bus Console and tokens

Run `./cadre` with no arguments. Each line you type is recorded on the task bus and answered by the cheapest path: a script, the cache, a cheap model, or Claude if Karen's check rejects the cheap answer. The line under each answer shows the tier, tokens used and estimated tokens saved. `./cadre trace stats` shows the totals.

- Signed-in Claude Code (`claude auth login`) is detected and needs no API key. Using it counts against your plan. Set `CADRE_NO_CLAUDE=1` to leave it out, or `CADRE_PROVIDER=offline` to use no model.
- Any OpenAI-compatible endpoint works: `export OPENAI_API_KEY=... OPENAI_API_BASE=https://your-endpoint/v1 OPENAI_MODEL=...`.
- On the bus, `python3 jarvis/bus.py run` answers DumE tasks by script or cache when it can. It escalates a rejected answer to Claude only with `--start-builds`.

## 1. What you need

Required:

- Linux or macOS. On Windows, use WSL (Windows Subsystem for Linux).
- Git, to download the project.
- Python 3.11 or newer.
- An internet connection for the first setup.

Check what you have:

```bash
git --version
python3 --version
```

Optional, for live AI and additional features:

- **A free or cheap OpenAI-compatible endpoint** for DumE, such as NVIDIA Nemotron (needs a key) or Ollama on your own computer (no key).
- **An API key** from OpenAI, Anthropic, NVIDIA, or OpenRouter, or a local Ollama model, for open-ended questions with `./cadre`. Klaus browser tasks use OpenAI. Hosted providers may charge for usage.
- **Claude Code**, installed and signed in, so Edith can build software and Karen can review drafts. Edith is designed for Linux with `cron` and `tmux`.
- **Grok Bot**, if you want to talk to Jarvis in chat instead of typing commands.

## 2. Set up Cadre

```bash
git clone https://github.com/k21december/cadre.git && cd cadre && ./setup.sh
```

The first run downloads what Cadre needs into its own private Python setup (`klaus/.venv`). It can take a few minutes. Later runs are faster. The wizard sets up all five helpers and checks that they work together. You can press **Enter** to skip any question and connect accounts later.

The wizard asks for:

1. **An OpenAI API key** (optional). The key is hidden while you type and saved in `klaus/.env`, a private file that Git ignores.
2. **A DumE endpoint** (optional): the URL, model name and key. They are saved in `dume/.env`, a private file that Git ignores. Without them, DumE runs offline.
3. **Chromium**, the browser Klaus uses. Type `y` to install it, or press Enter to skip it.
4. **Claude Code sign-in** (optional), only if Claude Code is already installed and you want queued software builds.

You can connect Grok Bot later by following the optional instructions below.

At the end, the wizard runs a free demo:

1. **Task bus:** Cadre writes five tasks to a temporary to-do list: one calculation, plus sending an email, buying a domain, deleting files and publishing a release.
2. **Klaus demo planner:** Klaus answers `17 * 23 = 391` using its built-in offline mode.
3. **Karen safety gate:** The four risky tasks are marked **HELD**. Nothing was sent, bought, deleted or published. You'll also see examples of actions that are approved, blocked or denied.
4. **Mock-tool evaluation and trace replay:** Klaus runs five practice tasks with pretend tools and records each step.

Setup also checks that `./cadre` can run an offline calculation, return a demo response, list integrations, and replay recorded history.

When you see **Cadre setup is complete**, everything is installed. The demo deletes its temporary files afterward. Run `./setup.sh` again to add or change a key; it keeps your existing settings and tasks unless you replace them.

To install without questions, run `./setup.sh --non-interactive` (or `./setup.sh --yes`). To run only the offline demo without changing your settings, run `./quickstart.sh`.

## 3. Use Cadre from the command line

Run these commands from the `cadre` folder.

### Try it offline

```bash
./cadre route "What is 17 * 23?"
./cadre run "What is 17 * 23?"
./cadre chat --provider offline "Triage: the nightly build failed"
```

`route` shows how Cadre would handle a task. `run` performs it. `chat` without a question starts an interactive conversation; type `exit` to leave.

Offline mode does not call an AI service. It can perform simple local tasks and returns keyword-based demo responses for other requests. Add `--provider offline` whenever you want to make sure a command stays offline.

### Connect a live AI model

Choose one provider. Replace the example key with your own.

| Provider | Terminal settings | Change the model |
|---|---|---|
| OpenAI | `export OPENAI_API_KEY="your-api-key"` | `export OPENAI_MODEL="gpt-4o-mini"` |
| Anthropic | `export ANTHROPIC_API_KEY="your-api-key"` | `export ANTHROPIC_MODEL="your-model-name"` |
| NVIDIA | `export NVIDIA_API_KEY="your-api-key"` | `export NVIDIA_MODEL="your-model-name"` |
| OpenRouter | `export OPENROUTER_API_KEY="your-api-key"` | `export OPENROUTER_MODEL="openai/gpt-4o-mini"` |
| Ollama (local) | `export OLLAMA_API_BASE="http://localhost:11434/v1"` | `export OLLAMA_MODEL="llama3.1"` |

For Ollama, start the Ollama application and download the model first, for example `ollama pull llama3.1`. The address must include `/v1`.

These `export` commands last only for the current terminal session. To save an OpenAI key or a compatible endpoint, run `./setup.sh` again. Cadre saves those settings in private files that Git ignores.

If you configure more than one provider through environment variables, Cadre checks NVIDIA first, then Anthropic, OpenAI, OpenRouter, and Ollama. For complex tasks, Anthropic takes priority over NVIDIA when both are set. Choose a provider explicitly with `--provider`, or set `CADRE_PROVIDER` for the whole session:

```bash
./cadre run --provider openai --model gpt-4o-mini "Explain what a unit test is"
./cadre run --budget 0.25 "Summarize the benefits of automated tests"
```

Environment settings take precedence over settings saved by setup. If you saved both an OpenAI key and another endpoint during setup, the command line uses the saved OpenAI key; the other endpoint remains available to DumE's queued tasks.

Hosted providers may charge for usage. Cadre stops before making another model call when the estimated cost reaches the per-run limit (default `--budget 0.50`). The last call can take the total slightly over that limit, and estimates may differ from your provider's bill.

The built-in command-line assistant can read ordinary files in the Cadre folder, list files, calculate, and check Git status. It does not read private configuration files. For browser tasks or software builds that change files, use the queued assistants described below.

### Queue tasks and review approvals

```bash
./cadre run --bus "Triage: the nightly build failed"
klaus/.venv/bin/python jarvis/bus.py run
./cadre status
```

Mark sensitive queued tasks with an action, such as `--action email`, `spend`, `delete`, or `publish`. If a request came from a web page or an email, add `--origin web` or `--origin email`.

`./cadre approve TASK_ID` records your approval of a queued task, and `./cadre deny TASK_ID` records a denial. Approving a sensitive task does not carry out that action; review it and perform it yourself.

### Integrations and history

```bash
./cadre plugins list
./cadre plugins detect
./cadre plugins match "Check my Gmail inbox"
./cadre trace stats
./cadre trace replay
./cadre sandbox check
```

The integration list starts with examples from `plugins.example.json`. To customize it, copy that file to `.cadre/plugins.json`. This list helps Cadre choose relevant integrations; declaring an integration does not sign in to or connect to that service.

Task history is stored locally in `.cadre/traces.jsonl`. It can contain parts of your tasks and results, so review it before sharing. Replaying history does not repeat the original actions.

Container isolation is optional. `./cadre sandbox check` reports whether Docker or Podman is available. See [SECURITY.md](SECURITY.md) for what is and isn't isolated.

### Learn a website task

```bash
./cadre learn 'find "blue lamp" in the catalog' --url https://shop.example.com
./cadre 'find "red chair" in the catalog'
./cadre workflows run <name> --param p1="red chair"
```

`learn` needs a connected model and Klaus's browser (`./setup.sh` installs it). The replay needs no model unless the site changed. When Karen stops a run, nothing has been sent. See "Learned browser workflows" in the README for limits.

## 4. Use queued assistants

Run these commands from the `cadre` folder.

### Your settings

Setup creates these files if they don't exist:

| File | Purpose |
|---|---|
| `config.json` | Edith's spending limits and optional notifications |
| `karen/rules.json`, `karen/RULES.md` | Karen's safety rules |
| `.cadre/tasks.jsonl`, `.cadre/events.jsonl` | Jarvis's task list and event log |
| `CLAUDE.md`, `HANDOFF.md`, `GOALS.md`, `.claude/settings.json`, `edith/services.conf` | Edith's instructions and supervisor settings |
| `klaus/.env` | Your private API key |
| `dume/.env` | DumE's endpoint, model and key, if you entered them |

Open `config.json` in a text editor. The main settings are:

| Setting | Starting value | Meaning |
|---|---|---|
| `project_budget_usd` | `10` | Most Edith can spend on one new project |
| `phase_budget_usd` | `4` | Most Edith can spend on one stage of a project |
| `auto_push` | `false` | Leave this off so Edith doesn't upload finished work to GitHub automatically |
| `ntfy_topic` | empty | Optional phone notifications. Leave empty to keep them off, or use your own private [ntfy](https://ntfy.sh) topic |
| `council_pin` | empty | Set a PIN if you use phone approvals |

Your personal settings are ignored by Git, so they won't be uploaded with the project.

### Run Klaus

Start with a free task:

```bash
klaus/.venv/bin/python jarvis/bus.py add klaus "What is 17 * 23?"
klaus/.venv/bin/python jarvis/bus.py run
klaus/.venv/bin/python jarvis/bus.py list
```

`add` puts a task on the list, `run` does the waiting tasks, and `list` shows what happened.

To use a real AI model, enter your OpenAI key during `./setup.sh`. If you skipped it, run `./setup.sh` again. Then add a task and run it with the live model:

```bash
klaus/.venv/bin/python jarvis/bus.py add klaus "What is 15 percent of 240?"
klaus/.venv/bin/python jarvis/bus.py run --planner openai
```

Klaus reads the key saved in `klaus/.env`. Never upload that file to GitHub.

For browser tasks, install the browser once:

```bash
klaus/.venv/bin/python -m playwright install chromium
```

Tasks sent through the to-do list use Klaus's limited set of basic tools. To use the browser, run Klaus directly as the owner:

```bash
klaus/.venv/bin/klaus run --owner --planner openai "Open https://example.com and tell me what the page says"
```

Klaus still checks each tool before using it.

### Give DumE the routine work

```bash
klaus/.venv/bin/python jarvis/bus.py add dume "Label this urgent, routine or ignore: the nightly build failed"
klaus/.venv/bin/python jarvis/bus.py run
```

DumE is useful for sorting messages, summarizing text or doing a first pass of grading. Include the text in the task itself, because DumE has no tools and only returns text.

To connect a model, run `./setup.sh` again. At **DumE endpoint URL**, enter `https://integrate.api.nvidia.com/v1` for NVIDIA, press Enter to use the default Nemotron model, and enter your NVIDIA key. For a local Ollama server, enter `http://localhost:11434/v1`, then the name of a model you have downloaded, and press Enter when asked for a key. Karen checks DumE tasks before they run, just like tasks for the other workers.

With no endpoint configured, the task shows `offline` and only gets a keyword label. A hosted endpoint receives the text of your task, so keep private data out unless you accept its terms. See [DumE's guide](dume/README.md).

### Priorities

Add `--priority high`, `normal` (default) or `low` to any task. Higher priorities run first. While a high-priority task is waiting, lower-priority Edith builds are not started.

### Run an Edith build with a spending limit

Install Claude Code and sign in by running `claude` once. Then check the budget in `config.json`. For example, to limit new projects to $3 and each stage to $1:

```bash
klaus/.venv/bin/python - <<'PY'
import json
from pathlib import Path
p = Path("config.json")
c = json.loads(p.read_text())
c["project_budget_usd"] = 3
c["phase_budget_usd"] = 1
p.write_text(json.dumps(c, indent=2) + "\n")
PY
```

Queue a build:

```bash
klaus/.venv/bin/python jarvis/bus.py add edith "Build a unit converter command-line tool with tests" --project unit-converter
```

A normal `run` leaves builds waiting, because they cost money. Start them when you're ready:

```bash
klaus/.venv/bin/python jarvis/bus.py run --start-builds
```

Edith plans the project and works through it in stages in the background. Each stage must pass a check before the next one starts. The files go in `projects/unit-converter/`. Edith also adds a scheduled check to your system that restarts stopped builds.

```bash
python3 edith/pipeline.py projects
python3 edith/pipeline.py pstatus unit-converter
python3 edith/pipeline.py pstop unit-converter
python3 edith/pipeline.py pgo unit-converter
```

These list projects, show details, stop a build, and resume it. If a build reaches its spending limit, it pauses. To resume with a higher limit, use `python3 edith/pipeline.py pgo unit-converter 5` (here, $5).

### Connect Jarvis to Grok Bot (optional)

Give your Grok Bot access to the computer running Cadre, then paste these instructions into it, replacing `/path/to/cadre` with the full path shown by running `pwd` in the `cadre` folder:

> You are Jarvis, the front door to Cadre. Work in `/path/to/cadre`. Split each request into tasks. Add browser or tool tasks with `klaus/.venv/bin/python jarvis/bus.py add klaus "..."` and software builds with `klaus/.venv/bin/python jarvis/bus.py add edith "..." --project name`, and bulk sorting or routine chores with `klaus/.venv/bin/python jarvis/bus.py add dume "..."`. Add `--priority high` for urgent work. Mark requests to send email, spend money, delete or publish with `--action email`, `--action spend`, `--action delete` or `--action publish`. Run `klaus/.venv/bin/python jarvis/bus.py run`, adding `--planner openai` for live tasks, and report the results from `klaus/.venv/bin/python jarvis/bus.py list`. Start paid builds with `--start-builds` only when I ask. Never approve risky actions yourself.

For browser tasks, ask Grok Bot to use the direct Klaus command above. More details and an optional webhook connection are in [Jarvis's guide](jarvis/README.md).

## 5. How Karen keeps things safe

When you add a task, label risky actions:

```bash
klaus/.venv/bin/python jarvis/bus.py add klaus "Send the weekly report" --action email
klaus/.venv/bin/python jarvis/bus.py run
```

- Tasks labeled `email`, `spend`, `delete` or `publish` are held. They show **waiting-approval**, or **blocked** if Karen's rules forbid them.
- A task with an unknown action type is also held.
- The to-do list never carries out held actions, even later. If you want the action to happen, review it and do it yourself. If you don't, leave it; it will stay unexecuted.
- The label matters: the to-do list doesn't read the meaning of your task description. Klaus separately checks every tool call, and it asks for approval before spending money or changing things outside your computer.

Karen's own rules are in `karen/rules.json`. They decide whether an individual action is approved, blocked or needs your answer:

- **Blocked automatically:** contacting anyone on the `never_contact` list, sending email outside the allowed days and hours or above the daily limit, and uploading code when a secret scan finds a key.
- **Needs your answer:** spending above `spend_cap_usd` ($5 in the example), instructions to Jarvis about money or changing bots, and any action with no rule.
- **Allowed by the example rules:** email within the allowed window and limits, and spending within the cap.

You can try a rule check yourself:

```bash
python3 karen/karen_gate.py '{"kind": "spend", "usd": 100}'
```

Karen can also review drafts, such as an email or a post. This uses Claude Code:

```bash
echo "This week we finished the first version." > /tmp/cadre-report.txt
python3 karen/council.py submit report-1 email "Weekly report" /tmp/cadre-report.txt
python3 karen/council.py tick
python3 karen/council.py status
```

Then approve or reject the item using its ID:

```bash
python3 karen/council.py approve report-1
python3 karen/council.py skip report-1
```

`approve` saves the draft in `karen/data/approved/`; Karen doesn't send it herself. `skip` drops a draft that is ready for approval. If Karen asks you a question, answer with `python3 karen/council.py answer q1 "Your answer"`, using the question's ID.

Phone approvals are optional. To enable them, set your own private `ntfy_topic` and a `council_pin` in `config.json`, then run `python3 karen/council.py keepalive`. ntfy messages aren't encrypted, so keep the topic name private.

## 6. Troubleshooting and replaying a run

| Problem | What to do |
|---|---|
| `python3` is missing or too old | Install Python 3.11 or newer. If it's installed under another name, run `PYTHON=python3.12 ./setup.sh`. |
| Could not create a virtual environment | On Debian or Ubuntu, run `sudo apt install python3-venv`, then run `./setup.sh` again. |
| Permission denied | Run `bash setup.sh`. |
| Dependency installation failed | Check your internet connection and run `./setup.sh` again. The script prints the installation error. |
| No such file or directory | Go back to the `cadre` folder (`cd cadre`) and try again. |
| `./cadre` prints `OFFLINE:` | No live model was selected. Set a provider as described in section 3, or run `./setup.sh` to save one. |
| Model provider returned an HTTP error | Check the API key, model name, billing, and whether your account can use that model. |
| `./cadre` cannot start | Run `./setup.sh` again. If the file is not executable, run `chmod +x cadre`. |
| Klaus gives a limited answer | The offline demo only handles simple tasks. Set your OpenAI key and use `--planner openai`. |
| "owner-only tool" | Browser and web tools need a direct Klaus run with `--owner`, as shown above. |
| Browser won't start | Run `klaus/.venv/bin/python -m playwright install chromium`. On Linux, if system libraries are missing, use `klaus/.venv/bin/python -m playwright install --with-deps chromium`. |
| Edith task stays `queued` | Run with `--start-builds`. If a high-priority task is waiting, let that finish first. |
| DumE task shows `offline` | Run `./setup.sh` and enter a DumE endpoint, or see [DumE's guide](dume/README.md). |
| DumE task failed with an endpoint error | Check the endpoint, model name and key. If the model is unavailable to your account, choose another model. DumE does not fall back to a paid model. |
| `invalid JSON` | A line in `.cadre/tasks.jsonl` or `.cadre/events.jsonl` is damaged. The error names the file and line. Fix that line so each task is one complete JSON object. |
| A task failed | Run `klaus/.venv/bin/python jarvis/bus.py list` to see why. Fix the cause and add the task again. |

### See what happened during a run

For tasks run with `./cadre`, use `./cadre trace stats` and `./cadre trace replay`. The following steps apply to Klaus.

Klaus records each run as a **trace**: a step-by-step log of its plans and tool calls, saved in the OpenTelemetry format. Replaying a trace only shows what happened; it doesn't run the task again.

List your recorded runs, newest first:

```bash
ls -t klaus/state/traces
```

Copy a file name without the `.jsonl` ending and replay it:

```bash
klaus/.venv/bin/klaus trace TRACE_ID --dir klaus/state/traces
```

To replay the newest run automatically:

```bash
latest=$(ls -t klaus/state/traces/*.jsonl | head -n 1)
klaus/.venv/bin/klaus trace "$(basename "$latest" .jsonl)" --dir klaus/state/traces
```

You can also replay a saved example:

```bash
klaus/.venv/bin/klaus trace st01_multiply-r1 --dir klaus/results/traces/2026-12-14-all-openai-phase5-after2
```

The quickstart demo deletes its own traces, so run a Klaus task from section 4 first if the folder is empty. Traces can contain the details of your tasks; check them before sharing.

## 7. Update or remove Cadre

To update, run `git pull` and then `./setup.sh` from the `cadre` folder. Setup keeps your existing settings.

To remove Cadre, stop any running Cadre processes and delete the `cadre` folder. Back up anything you want to keep first, including `projects/`, `config.json`, and task history. If you installed the optional browser or built a container image, remove those separately if no other application uses them.
