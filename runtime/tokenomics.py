"""Token minimisation: fingerprint cache, context slicer, output compactor, accounting.

Token counts here are estimates (about 4 characters per token). Providers that
report real usage are recorded with their own numbers; savings are always an
estimate against the naive baseline described in `naive_tokens`.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

_SKIP_DIRS = {".git", ".cadre", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
_IMPORTANT = re.compile(r"(error|exception|traceback|fail(ed|ure)?|fatal|warning|assert|panic|denied)", re.I)
_VOLATILE = re.compile(r"\b(now|today|tonight|yesterday|latest|current(ly)?|recent|time|date|status|inbox|random|weather)\b", re.I)
_SECRET_NAMES = {".env", "secrets.env", "config.json", "profile.json"}


def est_tokens(value: Any) -> int:
    if not value:
        return 0
    text = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
    return max(1, len(text) // 4)


def cache_dir() -> Path:
    base = os.environ.get("CADRE_CACHE_DIR")
    if base:
        return Path(base)
    bus = os.environ.get("CADRE_BUS_DIR")
    return (Path(bus) if bus else Path(__file__).resolve().parent.parent / ".cadre") / "cache"


def fingerprint(path: Path | str) -> str:
    """Content hash of a file, or of a directory listing. Missing paths are stable too."""
    p = Path(path)
    if p.is_file():
        return hashlib.sha256(p.read_bytes()).hexdigest()
    if p.is_dir():
        names = sorted(c.name + ("/" if c.is_dir() else "") for c in p.iterdir() if c.name not in _SKIP_DIRS)
        return hashlib.sha256("\n".join(names).encode()).hexdigest()
    return "missing"


class Cache:
    """Results keyed by request, valid only while every file they depended on is unchanged."""

    def __init__(self, directory: Path | str | None = None):
        self.dir = Path(directory) if directory else cache_dir()

    @staticmethod
    def key(*parts: Any) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            entry = json.loads((self.dir / f"{key}.json").read_text(encoding="utf-8"))
            if all(fingerprint(p) == h for p, h in entry["deps"].items()):
                return entry
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        return None

    def put(self, key: str, output: str, deps: list[Path] | None = None, **extra: Any) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            entry = {"output": output, "deps": {str(p): fingerprint(p) for p in deps or []}, **extra}
            tmp = self.dir / f".{key}.{os.getpid()}"
            tmp.touch(mode=0o600)
            tmp.write_text(json.dumps(entry), encoding="utf-8")
            tmp.replace(self.dir / f"{key}.json")
        except OSError:
            pass  # a cache that cannot be written only costs tokens


def is_volatile(goal: str) -> bool:
    """Requests about the changing outside world are never answered from cache."""
    return bool(_VOLATILE.search(goal))


def is_private(rel: Path) -> bool:
    for part in rel.parts:
        low = part.lower()
        if low in {".git", ".cadre", ".venv", ".ssh", ".aws"} or low in _SECRET_NAMES:
            return True
        if low.startswith(".env.") and low != ".env.example":
            return True
    return rel.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}


def referenced_files(goal: str, root: Path) -> list[Path]:
    """Workspace files named in the request (private files are never picked up)."""
    root = root.resolve()
    found: list[Path] = []
    for word in re.findall(r"[\w./\-]+\.\w+", goal):
        p = (root / word).resolve()
        if p.is_file() and root in p.parents and not is_private(p.relative_to(root)) and p not in found:
            found.append(p)
    return found


def cap_tokens(text: str, max_tokens: int) -> str:
    """Hard cap: keep the start, the end and any error lines from the middle."""
    budget = max(0, max_tokens) * 4
    if len(text) <= budget:
        return text
    marker = "\n[... {} chars cut ...]\n"
    room = max(0, budget - 40)
    head, tail = text[: room * 5 // 10], text[len(text) - room * 3 // 10:] if room * 3 // 10 else ""
    middle = text[len(head): len(text) - len(tail)]
    picked = "\n".join(l[:200] for l in middle.splitlines() if _IMPORTANT.search(l))[: room * 2 // 10]
    cut = marker.format(len(middle) - len(picked))
    return (head + cut + (picked + "\n" if picked else "") + tail)[:budget]


def compact_output(text: str, max_tokens: int = 1000) -> str:
    """Shrink logs, diffs and tool output. Small output is returned untouched."""
    if est_tokens(text) <= max_tokens:
        return text
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    lines = text.splitlines()
    if text.startswith("diff --git") or re.search(r"^@@ ", text, re.M):
        lines = [l for l in lines if l.startswith(("diff --git", "@@", "+", "-"))]
    out: list[str] = []
    previous, repeats = None, 0
    for line in lines + [None]:
        shape = re.sub(r"\d+", "#", line) if line is not None else None
        # collapse runs that differ only in numbers, but never hide an error line
        if line is not None and shape == previous and not _IMPORTANT.search(line):
            repeats += 1
            continue
        if repeats:
            out.append(f"[{repeats} similar lines]")
        repeats, previous = 0, shape
        if line is not None:
            out.append(line)
    return cap_tokens("\n".join(out), max_tokens)


def slice_text(text: str, *, start: int | None = None, end: int | None = None,
               symbol: str | None = None, pattern: str | None = None, context: int = 3) -> str:
    """Return only the lines, symbol or matches asked for, with line numbers."""
    lines = text.splitlines()

    def numbered(a: int, b: int) -> str:
        return "\n".join(f"{i + 1}:{lines[i]}" for i in range(max(0, a), min(len(lines), b)))

    if symbol:
        try:
            for node in ast.walk(ast.parse(text)):
                if getattr(node, "name", None) == symbol and hasattr(node, "end_lineno"):
                    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
                    return numbered(first - 1, node.end_lineno)
        except (SyntaxError, ValueError):
            pass
        pattern = pattern or rf"\b{re.escape(symbol)}\b"
        context = max(context, 15)
    if pattern:
        try:
            rx = re.compile(pattern)
        except re.error:
            rx = re.compile(re.escape(pattern))
        spans: list[list[int]] = []
        for i, line in enumerate(lines):
            if rx.search(line):
                a, b = i - context, i + context + 1
                if spans and a <= spans[-1][1]:
                    spans[-1][1] = b
                else:
                    spans.append([a, b])
        return "\n...\n".join(numbered(a, b) for a, b in spans) or "(no matching lines)"
    if start or end:
        return numbered((start or 1) - 1, end or len(lines))
    return text


def naive_tokens(system: str, goal: str, schemas: list[dict[str, Any]], files: list[Path], output: str) -> int:
    """Baseline: one call that sends every tool schema and every named file in full."""
    total = est_tokens(system) + est_tokens(goal) + est_tokens(output)
    total += sum(est_tokens(s) for s in schemas)
    for p in files:
        total += p.stat().st_size // 4
    return total


def run_cached_script(command: list[str], inputs: list[str] | None = None, *, cwd: Path | str | None = None,
                      cache: Cache | None = None, max_tokens: int = 1000, timeout: int = 300) -> dict[str, Any]:
    """Run a script once; replay its output while the script and its inputs are unchanged.

    Only for scripts whose output depends on their arguments and the listed inputs.
    Failed runs are never cached.
    """
    root = Path(cwd or Path.cwd()).resolve()
    cache = cache or Cache()
    deps = [(root / i).resolve() for i in inputs or []]
    deps += [p for a in command if (p := (root / a).resolve()).is_file() and p not in deps]
    key = cache.key("script", str(root), command, [str(d) for d in deps])
    hit = cache.get(key)
    if hit:
        return {"output": hit["output"], "exit_code": 0, "cache_hit": True}
    proc = subprocess.run(command, cwd=root, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=False)
    output = compact_output((proc.stdout + proc.stderr).strip(), max_tokens)
    if proc.returncode == 0:
        cache.put(key, output, deps)
    return {"output": output, "exit_code": proc.returncode, "cache_hit": False}
