"""Lint for spoken replies: warm, short, no lists, no markdown, no jargon."""
import re

MAX_SENTENCES, MAX_WORDS = 3, 60
JARGON = {"api", "json", "regex", "subprocess", "stdout", "stderr", "pid", "pgid", "endpoint",
          "webhook", "payload", "cli", "repo", "p25", "p75", "percentile", "null", "traceback"}
_LIST = re.compile(r"^\s*([-*\u2022]|\d+[.)])\s+", re.M)
_MD = re.compile(r"(\*\*|__|`|^#+\s|\[[^\]]+\]\([^)]+\))", re.M)


def _sentences(text: str) -> list[str]:
    # Mask decimals and URLs/domains so "$2.50" or "github.com" don't count as sentence ends.
    masked = re.sub(r"(\S)\.(\S)", r"\1\2", text)
    return [s for s in re.split(r"[.!?]+(?:\s|$)", masked) if s.strip()]


def lint_say(text: str) -> list[str]:
    problems = []
    if not text.strip():
        problems.append("empty")
    if len(_sentences(text)) > MAX_SENTENCES:
        problems.append(f"more than {MAX_SENTENCES} sentences")
    if _LIST.search(text):
        problems.append("bullet or numbered list")
    if _MD.search(text):
        problems.append("markdown")
    if len(text.split()) > MAX_WORDS:
        problems.append(f"over {MAX_WORDS} words")
    words = {w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)}
    bad = sorted(words & JARGON)
    if bad:
        problems.append("jargon: " + ", ".join(bad))
    return problems
