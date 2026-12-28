# Contributing to Cadre

Thanks for helping improve Cadre. By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).

## Development setup

You need Git and Python 3.11 or newer on Linux or macOS.

```bash
git clone https://github.com/k21december/cadre.git
cd cadre
./setup.sh --non-interactive
klaus/.venv/bin/pip install -r klaus/requirements-dev.txt
git switch -c my-change
```

Keep core dependencies in `klaus/requirements.txt`. Put integrations that most users do not need in `klaus/requirements-optional.txt`.

## Run tests

Run these commands from the repository root:

```bash
(cd klaus && .venv/bin/python -m pytest -q)
klaus/.venv/bin/python -m pytest -q jarvis karen edith dume tests
(cd klaus && .venv/bin/python -m ruff check klaus tests scripts evals)
bash -n setup.sh quickstart.sh
./quickstart.sh
```

Use offline or simulated providers in tests. Tests must not require personal API keys or make paid model calls.

For the full Klaus check, which also builds the web console and needs Node.js 22, run:

```bash
cd klaus && make check
```

GitHub Actions runs the test suites on fresh installations on macOS and Ubuntu with Python 3.11, 3.12, and 3.13.

## Add a plugin

1. Copy `plugins.example.json` to `.cadre/plugins.json`, or edit the example if the plugin should ship as an example.
2. Add a plugin entry with a unique `name`, `kind`, `domains`, and a list of `tools`. Each tool needs a unique `name`, a `description`, JSON Schema `parameters`, and an `action_kind`.
3. Set `side_effect` to `true` and use the correct action kind (for example `email`, `delete`, or `publish`) for any tool that changes data or contacts other people.
4. Check the declaration:

```bash
./cadre plugins list --all
./cadre plugins match "your example task"
```

The JSON registry only declares integrations. To make a tool executable, add a `Tool` with a handler to the `ToolRegistry` in [`runtime/direct_agent.py`](runtime/direct_agent.py), or pass your own registry to `DirectAgent`. Every tool call must go through Karen's checks. Add tests for successful calls and for blocked calls from external origins. Never store credentials in plugin files.

## Add a model provider

Model providers live in [`runtime/providers.py`](runtime/providers.py).

- For an OpenAI-compatible service, reuse `OpenAICompatibleProvider` with the service's base URL, model, and API key.
- For a different API, subclass `Provider` and implement `chat(messages, tools=None, temperature=0.2, max_tokens=1024)`, returning an `LLMResponse` with text, tool calls, and token usage.
- Add the provider name to `provider_from_env()` and read credentials from environment variables. Do not follow HTTP redirects when sending credentials.
- Add offline tests using simulated responses, and document the new environment variables in `README.md`, `MANUAL.md`, and `./cadre --help`.

## Open a pull request

1. Create a branch from `main` and keep the change focused.
2. Add or update tests and documentation for user-visible changes.
3. Run the tests above and verify a fresh installation if you changed setup or dependencies.
4. Check your changes for secrets and personal information. If you have Gitleaks installed, run `gitleaks git --redact .` or, on older versions, `gitleaks detect --redact`.
5. Push your branch and open a pull request against `main`. Describe the problem, the change, and how you tested it.
6. Make sure GitHub Actions passes and address review feedback.

Report security issues privately as described in [SECURITY.md](SECURITY.md).
