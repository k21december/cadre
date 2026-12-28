# Karen: the reviewer

Karen checks work before it reaches you, and checks it again before it leaves the box. You only approve things and answer questions.

She has two halves:

- **The gate** (`karen_gate.py`) is plain rules with no AI. Everything that would leave the system goes through it: emails, git pushes, spending, and every instruction to Jarvis. It answers approve, block or ask, and logs the decision on the task board. An action with no rule is an "ask".
- **The review** (`council.py`) uses Claude Code with a dollar cap per call. She reads each draft against your written rules and approves it, fixes it, drops it, or asks you one short question. She checks her own fixes too, at most twice.

She can't send, publish or buy anything. An approved item waits in `data/approved/` for whatever sends it.

The [task bus](../jarvis/README.md) checks every task for Edith, Klaus and [DumE](../dume/README.md) against Karen's gate before running it. DumE has no tools and returns only text.

## How work moves

1. Any agent submits a draft: `python3 council.py submit <id> <kind> "<label>" <file>`.
2. `council.py tick` reviews new drafts and any build that paused. Cron runs it every 30 minutes.
3. What passes shows up as "Ready". You approve it from the command line or a button in a phone notification.
4. Your answers to her questions are added to `RULES.md`, so she doesn't ask twice.

She also keeps the shared state the other agents use: the task board (`board.py`), what each agent is doing right now (`now.py`), and a status snapshot (`council.py snapshot`).

## Set it up

```
cp rules.example.json rules.json      # the gate: send window, daily cap, spend cap, risky words
cp RULES.example.md RULES.md          # the review: your rules in plain words
cp ../config.example.json ../config.json
python3 council.py status
```

It is standard-library Python. Reviews, `ask` and `plan` need Claude Code installed and signed in. Phone messages need an ntfy topic in `config.json`; set `council_pin` too, so that knowing the topic isn't enough to approve something. ntfy messages are not encrypted, so keep the topic private.

`status.json` holds everything on your board. Keep it private and never publish it unencrypted.

## What is different from the one I run

My own copy also has reviewers for my personal work, a longer chat memory and browser push notifications. Those are left out. The gate, the review loop and the board are the same idea with example rules.

## Tests

`python3 -m pytest karen` from the repo root. They use a fake Claude and a temp folder.
