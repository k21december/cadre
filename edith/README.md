# Edith: my setup around Claude Code

Edith is Claude Code running on an always-on Linux box. Claude Code does the engineering. This folder is what I built around it so it keeps working when I'm not watching: rules, a hand-off file, a supervisor for long builds, and scripts that bring everything back after a crash.

| File | What it does |
|---|---|
| `CLAUDE.template.md` | The instructions she reads every session: who is who, standing rules, and how to keep the context small |
| `HANDOFF.template.md` | The file she updates after each task, so a new session can pick up where the last one stopped |
| `pipeline.py` | Runs a build in phases, in the background, under a dollar cap |
| `session-keepalive.sh` | Restarts the Claude Code session and continues the last conversation |
| `services-keepalive.sh` | Restarts any service in `services.conf` that is down, and sends one message after an outage |
| `box-alive.sh`, `box-busy.sh` | Detect when the host paused the box, and keep it active while a job runs |
| `hooks/`, `settings.example.json` | Block a git push that contains a key, protect test files from edits, and record her current step in Karen's status file |

Send bulk triage, summaries and other routine text work to [DumE](../dume/README.md), which uses a free or cheap model and keeps your Claude Code budget for Edith. While a high-priority task is waiting on the task bus, lower-priority Edith builds do not start.

## The build supervisor

```
python3 pipeline.py create <name> "<goal>"
python3 pipeline.py projects
python3 pipeline.py pnote <name> "<guidance>"
```

Claude Code plans the build and gives every phase a check command. Then the phases run one after another:

- **A phase is done only when its check passes.** An engine saying "done" is not proof. A failed check goes back with its output and the instruction not to weaken it.
- **Failures are sorted by kind.** A usage limit waits for the reset, a network error backs off and retries, and a run that used up its turns continues. Only a real error counts against the phase.
- **Quiet runs are stopped.** If the engine goes silent, or stays busy without changing a file, it is killed and restarted with a note to find what blocked it.
- **Money is capped twice.** Each run has a limit, and so does the whole project.
- **Workers come back.** Cron restarts a dead worker. Five crashes in an hour park the build instead.

A paused build goes to [Karen](../karen/README.md), who sends back a fix or asks you.

## Keeping the context small

Long sessions fill up, and the summary that replaces them loses detail. The rules in the template keep that rare: big jobs go to a subagent that returns a short summary, logs go to files, and `HANDOFF.md` is updated after every task. After a compaction she reads that file first.

## Set it up

```
cp edith/CLAUDE.template.md CLAUDE.md            # then fill in the blanks
cp edith/HANDOFF.template.md HANDOFF.md
cp edith/services.example.conf edith/services.conf
mkdir -p .claude && cp edith/settings.example.json .claude/settings.json
crontab -e                                       # lines are in edith/crontab.example
```

Running `pipeline.py` with any project command also adds its own 10-minute restart check to your crontab.

## What needs my kind of box

Linux with cron, tmux, and Claude Code installed and signed in. `session-keepalive.sh` uses `claude remote-control`. The box scripts only matter on a host that pauses idle machines. Everything in `services.example.conf` assumes the rest of Cadre is set up.

By default the builder asks Claude Code for its "accept edits" mode. To give it more freedom, set `claude_permission_mode` in `config.json`, and only do that on a machine with nothing to lose.

## Tests

`python3 -m pytest edith` from the repo root. They use a fake engine and fake services, so they cost nothing.
