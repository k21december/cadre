# Cami: the voice and browsing assistant

Cami is one of the workers in Cadre: she handles voice and browsing, and gets tasks from [Jarvis](../jarvis/README.md) or the [HUD](../hud/README.md). She also has her own router, so she can become the front door later. A request arrives by voice, by text or from the HUD, and she sends it to the cheapest thing that can handle it. Most requests never reach an AI model: plain Python rules answer them in milliseconds, for free.

## Where a request goes

`cami/router.py` tries these in order and stops at the first match. The order is the safety design: the guard runs before everything else.

| Step | Example | What happens |
|---|---|---|
| 1. Guard | "send the email", "delete the folder" | Nothing runs. She asks for your tap first |
| 2. Jarvis | "ask Jarvis about the trading bots" | Karen's gate checks it, then it goes to [Jarvis](../jarvis/README.md) word for word |
| 3. Fast path | "open Canvas", "what's going on with rover", "how much would that build cost" | Plain Python answers |
| 4. Learned skill | a research question she answered before | The saved answer is replayed |
| 5. Too vague | "build an airplane" | One narrowing question |
| 6. Plain question | "what's waiting on me?" | [Karen](../karen/README.md) answers from the real status |
| 7. Work | "fix the login bug" | [Edith](../edith/README.md) runs it as a Claude Code job with a dollar cap. Research and drafts run the same way under Cami |

Two more checks sit in front of paid work (`cami/policy.py`): a login or CAPTCHA is handed to you, and an estimate over the cap asks before it starts. Estimates come from logs of past runs. With no logs yet, she says so instead of guessing.

## The parts

| File | Job |
|---|---|
| `router.py`, `sensitive.py`, `policy.py` | Decide what happens, and what needs your OK |
| `runner.py`, `edith.py` | Run Claude Code with a cost cap, live progress, and a Stop that kills the whole process group |
| `board.py` | The task board all agents share (stored by Karen) |
| `api.py`, `web/m.html` | The password-protected API the HUD and a phone use |
| `daemon.py` | Listens for `cami <text> #<pin>` on your ntfy topic |
| `computer/` | Her own Chromium, driven through the [Klaus](../klaus/README.md) browser worker, with takeover and hand back |
| `learn.py`, `estimate.py`, `nicknames.py` | Saved skills, cost estimates, and site names |

The voice itself runs in the HUD (`hud/src/realtime.ts`), which calls this API for anything Cami has to do.

## Run it

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -c 'from cami.router import route; print(route("open Canvas").to_json())'
.venv/bin/python -m cami.api set-password
.venv/bin/python -m cami.api serve
scripts/cami-daemon.sh start
```

Copy `../config.example.json` to `../config.json` for the ntfy topic and PIN. Other settings are environment variables:

| Variable | Meaning |
|---|---|
| `CADRE_WORKSPACE` | Where Claude Code runs and your rules files live. Default: the repo root |
| `CADRE_PROJECTS` | Your projects folder. Default: `projects/` in the workspace |
| `CADRE_GITHUB_USER` | Your GitHub page, for "open my rover GitHub" |
| `CADRE_HUD_ORIGIN` | The site that hosts your HUD. Only this origin may call the API from a browser |
| `CAMI_SERVE_HOST` | The HTTPS name of your box |
| `BOARD_TOKEN` | Lets Jarvis post results back. Made on first run if missing |

## Tests

```
.venv/bin/python -m pytest tests ../jarvis
```

They use a fake `claude`, fake webhooks and local pages, so they cost nothing. `tests/test_phase3_browser.py` starts a real browser on its own virtual screen and needs the tools below; skip it with `--ignore` if you don't have them. The tests of the live screen itself are not in this repo, because they stop the browser that is in use.

## What needs a Linux box

- The browser and its live view need `Xvfb`, `x11vnc`, `websockify`, noVNC in `/usr/share/novnc`, and Playwright's Chromium.
- The API binds your Tailscale address when Tailscale is up, and localhost otherwise. It refuses to listen on every interface.
- Jobs need Claude Code installed and signed in. Schematic drafts also need KiCad and its MCP server.

## Voice latency

One recorded session of three turns took 301, 610 and 750 ms from the end of speech to the first audio, a median of 610 ms ([results/voice-3turn.json](results/voice-3turn.json)). That is too few turns to describe typical latency. It leaves out the 400 ms of silence the server waits for before it decides you have stopped talking, and the microphone, wake word and status data were simulated.
