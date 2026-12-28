# DumE: the utility worker

DumE does the cheap, high-volume work: bulk triage, first-pass grading, summaries and other routine chores. It uses a free or low-cost model, so your Claude Code budget is kept for Edith.

It talks to any OpenAI-compatible chat endpoint. It has no tools and only returns text. It never falls back to a paid model: if the endpoint fails, the task fails.

## Configure

`./setup.sh` asks for an endpoint, a model and a key. Press Enter to skip. The settings are saved in `dume/.env` (mode 600, ignored by Git).

| Setting | Example |
|---|---|
| `DUME_BASE_URL` | `https://integrate.api.nvidia.com/v1`, or `http://localhost:11434/v1` for a local Ollama |
| `DUME_MODEL` | `nvidia/nemotron-3.5-super-vl-120b-a12b`, or the name of a model you pulled into Ollama |
| `DUME_API_KEY` | your key; leave empty for Ollama |

Environment variables win over `dume/.env`. If only `NVIDIA_API_KEY` is set, DumE uses NVIDIA's hosted Nemotron. A hosted endpoint receives the text of your tasks, so check its terms before sending anything private. Free tiers have rate limits.

With nothing configured, DumE runs offline: it returns a keyword label (urgent, routine or ignore), and the task is recorded as `offline`, not `done`.

## Use

```bash
klaus/.venv/bin/python jarvis/bus.py add dume "Label this: the nightly build failed"
klaus/.venv/bin/python jarvis/bus.py run
```

## Priority-gated routing

Every task has a priority: `high`, `normal` (default) or `low`. The bus runs higher priorities first. While a high-priority task is still waiting, lower-priority Edith builds are not started, so paid capacity goes to what matters most. DumE and Klaus tasks are not held by this gate. A build that already started keeps running.

## Tests

```bash
python3 -m pytest dume
```
