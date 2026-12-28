# Jarvis: the bridge to a Grok bot

Jarvis runs on Grok, in the cloud. This folder is my code and instructions around it. It has no Grok code, no keys and no real webhook address.

Jarvis is on my phone all day, so he is the way in when I am away from the computer. He passes requests to [Cami](../cami/README.md) and answers a few things himself, like searches on X.

| File | What it does |
|---|---|
| `grok.py` | Cami to Jarvis. Posts the owner's exact words to your Grok routine's webhook, retries once on a server error, and never logs the token |
| `relay.py` | Jarvis to Cami. A text message he forwards arrives at `POST /api/relay` and gets a short answer back |
| `routines/` | The instructions I give the bot: his main prompt, the text relay, the build relay and the keep-awake routine |

Both Python files are part of the `cami` package (`from cami import grok, relay`). They live here because they are the Jarvis side of it.

## What keeps it safe

- **Every instruction to Jarvis passes [Karen's](../karen/README.md) gate first.** Questions and reports go through. Anything that could move money or change a bot waits for your OK.
- **A forwarded text can ask, but it can't start anything.** A job, a browser task or a message to Jarvis is parked on the board until you approve it in the HUD. A text is untrusted input.
- **Two separate secrets.** `GROK_WEBHOOK_TOKEN` lets Cami call Jarvis. `BOARD_TOKEN` lets Jarvis call Cami, and it only opens the relay and the "post a result" route.

## Set it up

1. In Grok, make a routine with an inbound webhook. Put its address and token in `~/.config/jarvis/secrets.env` (mode 600):

   ```
   GROK_WEBHOOK_URL=https://example.com/your-routine-webhook
   GROK_WEBHOOK_TOKEN=your-token
   ```

2. Give Jarvis `BOARD_TOKEN` (Cami's API makes one on first start) and your box's address, using the prompts in `routines/`.

## What works where

`grok.py` only needs the webhook. For `relay.py` and result callbacks, Jarvis must be able to reach your box over HTTPS. Mine sits on a private Tailscale network that a cloud bot can't reach by default, so the relay needs a public route to those two paths, such as Tailscale Funnel. The webhook I use only acknowledges a message, so without callbacks Cami can say "Jarvis got it" but not what he answered.

## Tests

From `cami/`: `.venv/bin/python -m pytest ../jarvis`. They run against a fake webhook on localhost.
