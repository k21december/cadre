# Jarvis: front door and orchestrator

Jarvis runs on Grok Bot and is the front door to Cadre. It receives every request, splits the work into tasks, and writes each task to the [task bus](bus.py): [Edith](../edith/README.md) for builds and code changes, [Klaus](../klaus/README.md) for browser and tool work. It reads the event log and reports the result. Jarvis cannot approve risky actions; those wait for you through [Karen](../karen/README.md).

This folder contains my code and instructions around Grok Bot. It has no Grok code, no keys and no real webhook address.

## Task bus

Run `./quickstart.sh` from the repository root first. Then, from the same directory:

```bash
klaus/.venv/bin/python jarvis/bus.py add klaus "What is 17 * 23?"
klaus/.venv/bin/python jarvis/bus.py add edith "Build a unit converter CLI with tests" --project unit-converter
klaus/.venv/bin/python jarvis/bus.py run
klaus/.venv/bin/python jarvis/bus.py list
```

Each line appended to `.cadre/tasks.jsonl` is one task:

```json
{"id": "a1b2c3d4", "from": "jarvis", "worker": "klaus", "goal": "What is 17 * 23?", "action": "work"}
```

`.cadre/events.jsonl` records queued, running, done, failed, blocked and waiting-approval events. Set `CADRE_BUS_DIR` to store both files elsewhere.

- Klaus runs with the offline demo planner by default. Use `run --planner openai` with `OPENAI_API_KEY` for a live model.
- Edith builds stay queued until you run `run --start-builds`, because they call Claude Code and cost money. Edith enforces its project and phase dollar caps.
- Tasks marked `--action email`, `spend`, `delete` or `publish`, and tasks with an unknown action, are held before any worker runs. The bus never executes those held actions; handle them yourself after reviewing them.
- The bus checks that a Klaus run exits successfully and returns output. Reviewing the content of a result is a separate step for [Karen](../karen/README.md).

## Connect Grok Bot

Give your Grok Bot access to the machine running Cadre and tell it to act as the front door: split each request into tasks, append them with `jarvis/bus.py add`, run the bus, and read results with `jarvis/bus.py list`. Any orchestrator that can run these commands can use the same bus.

| File | What it does |
|---|---|
| `bus.py` | The file-backed task bus: dispatch to Edith and Klaus, hold risky actions, record events |
| `grok.py` | Posts the owner's exact words to your Grok routine's webhook, retries once on a server error, and never logs the token |
| `relay.py` | Receives a forwarded text at `POST /api/relay` and returns a short answer |
| `routines/` | Example instructions for the bot: [builds](routines/builds.md), the main prompt, the text relay and the keep-awake routine |

## Optional webhook and text relay

1. In Grok, make a routine with an inbound webhook. Put its address and token in `~/.config/jarvis/secrets.env` (mode 600):

   ```
   GROK_WEBHOOK_URL=https://example.com/your-routine-webhook
   GROK_WEBHOOK_TOKEN=your-token
   ```

2. For the text relay and result callbacks, give Jarvis a separate `BOARD_TOKEN` and your machine's address. `GROK_WEBHOOK_TOKEN` authenticates calls to Jarvis; `BOARD_TOKEN` only opens the relay and the result-callback route.

`grok.py` only needs the webhook. For `relay.py` and result callbacks, Jarvis must be able to reach your machine over HTTPS, for example through a private network with a public route limited to those two paths.

## What keeps it safe

- **Every instruction to Jarvis passes [Karen's](../karen/README.md) gate first.** Questions and reports go through. Anything that could move money or change a bot waits for your OK.
- **A forwarded text can ask, but it can't start anything.** A job, a browser task or a message to Jarvis is parked on the board until you approve it. A text is untrusted input.
- **Tasks from web pages, posts or email are untrusted.** They can never lead to sending or spending without your approval.

## Tests

From the repository root, with pytest installed:

```bash
python3 -m pytest jarvis
```

The webhook tests run against a fake webhook on localhost.
