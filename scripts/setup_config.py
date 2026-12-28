#!/usr/bin/env python3
"""Local configuration helpers for setup.sh. Never prints secret values."""
from __future__ import annotations

import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "klaus" / ".env"
DUME_ENV = ROOT / "dume" / ".env"


def fail(message: str):
    raise SystemExit(f"Cadre setup: {message}")


def private(path: Path):
    rel = path.relative_to(ROOT).as_posix()
    if path.is_symlink():
        fail(f"{rel} is a symbolic link. Move it aside and run ./setup.sh again.")
    if path.exists() and not path.is_file():
        fail(f"{rel} exists and is not a file.")
    if (ROOT / ".git").exists():
        tracked = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "--error-unmatch", "--", rel],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if tracked.returncode == 0:
            fail(f"{rel} is tracked by Git. Refusing to store private settings there.")
        ignored = subprocess.run(
            ["git", "-C", str(ROOT), "check-ignore", "-q", "--", rel],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if ignored.returncode != 0:
            fail(f"{rel} is not ignored by Git. Add it to .gitignore before running setup.")


def create(rel: str, content: bytes):
    path = ROOT / rel
    if path.exists() or path.is_symlink():
        if not path.is_file():
            fail(f"{rel} exists and is not a readable file.")
        print(f"  kept     {rel}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        fail(f"{rel} appeared during setup. Run ./setup.sh again.")
    with os.fdopen(fd, "wb") as f:
        f.write(content)
    print(f"  created  {rel}")


def copy(src: str, dst: str):
    create(dst, (ROOT / src).read_bytes())


def encode(value: str) -> str:
    slash = chr(92)
    return "'" + value.replace(slash, slash + slash).replace("'", slash + "'") + "'"


def write_env(text: str):
    private(ENV)
    fd, name = tempfile.mkstemp(prefix=".env.", dir=ENV.parent)
    try:
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(text)
        os.replace(name, ENV)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def replace_env(text: str, key: str, value: str) -> str:
    from dotenv.parser import parse_stream

    nl = chr(10)
    line = f"{key}={encode(value)}" + nl
    output = []
    found = False
    for binding in parse_stream(io.StringIO(text)):
        if binding.key == key:
            if not found:
                output.append(line)
                found = True
        else:
            output.append(binding.original.string)
    result = "".join(output)
    if not found:
        if result and not result.endswith(nl):
            result += nl
        result += line
    return result


def initialize():
    private(ENV)
    private(ROOT / "config.json")
    config = json.loads((ROOT / "config.example.json").read_text())
    # The example topic is a public placeholder. Leave phone notifications off
    # until the owner chooses a private topic.
    if config.get("ntfy_topic") == "your-alerts-topic":
        config["ntfy_topic"] = ""
    create("config.json", (json.dumps(config, indent=2) + chr(10)).encode())
    copy("karen/rules.example.json", "karen/rules.json")
    copy("karen/RULES.example.md", "karen/RULES.md")

    tick = chr(96)
    instructions = (ROOT / "edith/CLAUDE.template.md").read_text()
    instructions = instructions.replace("# <Your name>'s workspace", "# Cadre workspace")
    cmd = tick + "python3 karen/council.py keepalive" + tick
    instructions = instructions.replace(
        "| <name> | " + tick + "<command>" + tick + " | " + tick + "<command>" + tick + " |",
        f"| karen listener | {cmd} | {cmd} |",
    )
    create("CLAUDE.md", instructions.encode())
    handoff = [
        "# Handoff", "", "## In progress", "- Nothing yet.", "",
        "## Waiting on the owner", "- Nothing yet.", "",
        "## Background jobs", "- None.", "",
        "## Do not redo", "- Nothing yet.", "",
    ]
    create("HANDOFF.md", chr(10).join(handoff).encode())
    create("GOALS.md", chr(10).join(["# Goals", "", "Add the goals for your projects here.", ""]).encode())
    copy("edith/services.example.conf", "edith/services.conf")
    copy("edith/settings.example.json", ".claude/settings.json")
    (ROOT / "projects").mkdir(exist_ok=True)

    if ENV.exists():
        os.chmod(ENV, 0o600)
        print("  kept     klaus/.env")
    else:
        text = (ROOT / "klaus/.env.example").read_text()
        write_env(replace_env(text, "KLAUS_OWNER_PASSWORD", ""))
        print("  created  klaus/.env")

    sys.path.insert(0, str(ROOT / "jarvis"))
    from bus import Bus

    bus = Bus()
    with bus.lock():
        for path in (bus.tasks, bus.events):
            if not path.exists():
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                print(f"  created  {path}")
            else:
                print(f"  kept     {path}")


def save(key: str):
    if key != "OPENAI_API_KEY":
        fail("Unknown secret setting.")
    value = sys.stdin.read()
    if key == "OPENAI_API_KEY":
        value = value.strip()
    if not value:
        return
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        fail("The entered value contains control characters; it was not saved.")
    if "$" + "{" in value:
        fail("The entered value contains a variable placeholder; it was not saved.")
    if key == "OPENAI_API_KEY" and any(c.isspace() for c in value):
        fail("The API key contains whitespace; it was not saved.")

    from dotenv import dotenv_values

    private(ENV)
    text = ENV.read_text() if ENV.exists() else ""
    updated = replace_env(text, key, value)
    if dotenv_values(stream=io.StringIO(updated), interpolate=False).get(key) != value:
        fail("Could not encode the entered value; it was not saved.")
    write_env(updated)
    print(f"  saved    {key} to klaus/.env (private, mode 600)")


def save_dume():
    """Read base URL, model and key (one per line) from stdin into dume/.env."""
    lines = (sys.stdin.read().split(chr(10)) + ["", "", ""])[:3]
    values = [v.strip() for v in lines]
    if not values[0]:
        return
    sys.path.insert(0, str(ROOT / "dume"))
    import dume

    if any(any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in v) for v in values):
        fail("DumE settings cannot contain spaces or control characters; nothing was saved.")
    for key, value in zip(dume.KEYS, values):
        os.environ[key] = value
    try:
        dume.settings()
    except ValueError as exc:
        fail(f"{exc}; nothing was saved.")
    private(DUME_ENV)
    fd, name = tempfile.mkstemp(prefix=".env.", dir=DUME_ENV.parent)
    try:
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write("".join(f"{k}={v}" + chr(10) for k, v in zip(dume.KEYS, values) if v))
        os.replace(name, DUME_ENV)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    print("  saved    DumE settings to dume/.env (private, mode 600)")


def verify():
    def load(rel):
        try:
            data = json.loads((ROOT / rel).read_text())
        except (OSError, ValueError):
            fail(f"{rel} is missing or is not valid JSON.")
        if not isinstance(data, dict):
            fail(f"{rel} must contain a JSON object.")
        return data

    config = load("config.json")
    for key in ("project_budget_usd", "phase_budget_usd"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            fail(f"config.json: {key} must be a positive number.")
    load(".claude/settings.json")
    for rel in ("edith/pipeline.py", "karen/council.py", "jarvis/bus.py", "dume/dume.py"):
        ast.parse((ROOT / rel).read_text(), filename=rel)
    for rel in ("CLAUDE.md", "HANDOFF.md", "GOALS.md", "edith/services.conf", "karen/RULES.md"):
        if not (ROOT / rel).is_file():
            fail(f"{rel} is missing.")

    sys.path.insert(0, str(ROOT / "jarvis"))
    from bus import Bus, gate, load_karen

    bus = Bus()
    try:
        bus.state()
    except ValueError as exc:
        fail(str(exc))
    rules = load("karen/rules.json")
    karen = load_karen()
    try:
        karen.decide({"kind": "jarvis", "text": "What is the project status?"}, rules)
        for kind in ("email", "spend", "delete", "publish", "unknown"):
            decision, _ = gate({"kind": kind})
            if decision == "approve":
                fail(f"Karen did not hold the {kind} action.")
    except (KeyError, TypeError, ValueError, re.error):
        fail("karen/rules.json is invalid. Compare it with karen/rules.example.json.")

    private(ENV)
    if ENV.stat().st_mode & 0o077:
        fail("klaus/.env must be private (chmod 600 klaus/.env).")
    print("  PASS     Jarvis task bus and existing task data")
    print(f"  PASS     Edith supervisor: {config['project_budget_usd']:g} USD per project, {config['phase_budget_usd']:g} USD per phase")
    print("  PASS     Karen rules: risky and unknown actions are held")
    if DUME_ENV.exists() and DUME_ENV.stat().st_mode & 0o077:
        fail("dume/.env must be private (chmod 600 dume/.env).")
    sys.path.insert(0, str(ROOT / "dume"))
    import dume

    try:
        endpoint = dume.settings()
    except ValueError as exc:
        fail(f"DumE: {exc}")
    print(f"  PASS     DumE: {endpoint['model'] if endpoint else 'offline (no endpoint configured)'}")
    print("  PASS     Private account settings")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "init":
        initialize()
    elif command == "save" and len(sys.argv) == 3:
        save(sys.argv[2])
    elif command == "save-dume":
        save_dume()
    elif command == "verify":
        verify()
    else:
        fail("Unknown helper command.")
