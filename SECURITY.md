# Security policy

## Supported versions

Security fixes are provided for the latest release on the `main` branch. Please update to the latest version before reporting a problem.

## Reporting a vulnerability

Please do not disclose security vulnerabilities in public issues, pull requests, or discussions.

1. Open the repository's [Security tab](https://github.com/k21december/cadre/security). If **Report a vulnerability** is available, use it to send a private report.
2. If private reporting is unavailable, open a [minimal issue](https://github.com/k21december/cadre/issues/new) asking the maintainers for a private security contact. Do not include vulnerability details, logs, or personal information.
3. In the private report, include the affected version or commit, your operating system, the impact, and the steps needed to reproduce the issue. Remove API keys and personal data.

The maintainers will review the report, work on a fix, and coordinate disclosure with the reporter. Please allow time for a fix before publishing details. Test only against installations you own or are authorized to assess.

## Security model

### Karen approval checks

Karen is a rule-based checker in [`karen/karen_gate.py`](karen/karen_gate.py). It checks tool actions and queued tasks before execution.

- Read-only actions, such as reading files and calculating, are allowed.
- Sensitive actions, such as sending email, spending money, deleting files, and publishing, require approval or are blocked according to the rules.
- Unknown actions are not automatically approved.
- Tasks carry an origin. Tasks from the user, owner, or local command line are treated as user requests. Tasks marked as coming from the web, email, webhooks, or other external sources are blocked from sensitive actions.
- The default command-line tools are read-only and restricted to the workspace. They refuse to read common credential and private configuration files.

Mark external requests with `--origin web`, `--origin email`, or `--origin external`, and label sensitive queued tasks with the appropriate `--action`. Karen is an application-level check, not an operating-system security boundary. The default origin is `user`, so callers must label external input correctly.

### Container sandbox

The sandbox runner in [`sandbox/`](sandbox/) executes commands through Docker or Podman when available. Containers run as a non-root user, drop Linux capabilities, prevent privilege escalation, use a read-only root filesystem, and apply resource limits. The control directory is mounted read-only, and the worker has a separate writable workspace. External-origin tasks run with container networking disabled.

Build the worker image before using the container runner:

```bash
docker build -f sandbox/Dockerfile.worker -t cadre-worker:v2 sandbox
```

If neither Docker nor Podman is available, the runner falls back to a local subprocess with a reduced environment that excludes API keys. **This fallback is not an isolation boundary**: it does not enforce filesystem or network isolation. Pass `allow_local_fallback=False` to `SandboxRunner.run()` to refuse local execution when no container runtime is available.

The built-in `./cadre run` and `./cadre chat` commands run on the host and use Karen to check their tools; they do not automatically place every task in a container. Use a dedicated virtual machine or container for untrusted workloads.

### Credentials and data

- Setup stores keys in `klaus/.env` and `dume/.env`, readable only by your user. These files are ignored by Git.
- Never commit API keys, and do not put credentials in plugin configuration files.
- Hosted model providers receive your prompts and any tool output used to answer them.
- Local task history in `.cadre/` can contain parts of prompts and results. Review it before sharing.
- Only install plugins, integrations, and container images you trust.

Cadre reduces risk but cannot guarantee that a model will never follow malicious instructions. Keep dependencies updated and review sensitive actions yourself.
