"""App and site nicknames: turn "Canvas" or "my filing-intel GitHub" into a URL or Mac app.

Seed list lives in data/nicknames.json (committed); names Cami learns go to
data/runtime/nicknames.json. Plain code, no AI, no network.
"""
import difflib
import json
import os
import re
import subprocess
from pathlib import Path

from cami import DATA, PROJECTS, RUNTIME

SEED_PATH = DATA / "nicknames.json"
RUNTIME_PATH = RUNTIME / "nicknames.json"
PROJECTS_DIR = PROJECTS
GITHUB_USER = os.environ.get("CADRE_GITHUB_USER", "https://github.com/your-name")

FILLER = {"the", "my", "a"}
MAC_WORDS = {"app", "mac"}
NOT_REPO = FILLER | MAC_WORDS | {"repo", "page", "profile", "on", "open"}


def _norm(text):
    """Lowercase, punctuation to spaces, drop filler words: 'the GitHub!' -> 'github'."""
    words = re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()
    return " ".join(w for w in words if w not in FILLER)


def _load(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        data = {}
    return {"sites": data.get("sites", {}), "apps": data.get("apps", {})}


def all_names(runtime_path=None):
    """Seed + runtime entries as {normalized name: [entry, ...]} (a name can be site and app)."""
    table = {}
    for path in (SEED_PATH, runtime_path or RUNTIME_PATH):
        data = _load(path)
        for name, url in data["sites"].items():
            table.setdefault(_norm(name), []).append({"kind": "site", "name": name, "url": url})
        for name, app in data["apps"].items():
            table.setdefault(_norm(name), []).append({"kind": "app", "name": name, "app": app})
    return table


def repo_names(projects_dir=None):
    """Folder names under projects/, plus each folder's origin repo name when it has one."""
    names = set()
    root = Path(projects_dir or PROJECTS_DIR)
    for d in (root.iterdir() if root.is_dir() else []):
        if not d.is_dir():
            continue
        names.add(d.name)
        try:
            url = subprocess.run(["git", "-C", str(d), "config", "--get", "remote.origin.url"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            url = ""
        if url:
            names.add(url.rstrip("/").split("/")[-1].split(":")[-1].removesuffix(".git"))
    return sorted(names)


def _pick(entries, phrase, context):
    """Site wins unless the owner said 'app' or 'mac'."""
    wants_app = bool(MAC_WORDS & set(_norm(phrase + " " + context).split()))
    for e in entries:
        if (e["kind"] == "app") == wants_app:
            return dict(e)
    return dict(entries[0])


def learn(name, url, runtime_path=None):
    """Save a site nickname to the runtime file. Only https URLs are allowed."""
    if not url.startswith("https://"):
        raise ValueError(f"nickname URL must be https://, got {url!r}")
    path = Path(runtime_path or RUNTIME_PATH)
    data = _load(path)
    data["sites"][name] = url
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written file


def resolve(phrase, context="", projects_dir=None, runtime_path=None):
    """Map a spoken name to {"kind": "site"|"app"|"ambiguous"|"unknown", ...}."""
    key = _norm(phrase)
    words = key.split()

    # 1. Repo on the owner's GitHub: "my filing-intel GitHub", "github rover".
    if "github" in words:
        repo_words = [w for w in re.sub(r"[^a-z0-9 _.-]", " ", phrase.lower()).split()
                      if w not in NOT_REPO and w != "github"]
        if repo_words:
            want = "-".join(repo_words)
            repos = repo_names(projects_dir)
            match = difflib.get_close_matches(want, [r.lower() for r in repos], n=1, cutoff=0.75)
            if match:
                repo = next(r for r in repos if r.lower() == match[0])
                return {"kind": "site", "name": f"{repo} GitHub", "url": f"{GITHUB_USER}/{repo}"}

    # 2. Exact name.
    table = all_names(runtime_path)
    bare = " ".join(w for w in words if w not in MAC_WORDS) or key
    if bare in table:
        return _pick(table[bare], phrase, context)

    # 3a. Every spoken word is a word of the name: "Docs" -> "docs one", "docs two".
    hits = [n for n in table if bare and set(bare.split()) <= set(n.split())]
    # 3b. Otherwise close spelling: "canvass" -> "canvas".
    if not hits:
        scores = sorted(((difflib.SequenceMatcher(None, bare, n).ratio(), n) for n in table),
                        reverse=True)
        hits = [n for s, n in scores if s >= 0.75 and s >= scores[0][0] - 0.05]
    if len(hits) == 1:
        return _pick(table[hits[0]], phrase, context)
    if len(hits) > 1:
        return {"kind": "ambiguous", "name": phrase,
                "candidates": sorted(table[n][0]["name"] for n in hits)}

    # 4. New short name: guess <name>.com and remember it.
    raw = phrase.strip()
    if re.fullmatch(r"[A-Za-z0-9]+( [A-Za-z0-9]+)?", raw):
        url = "https://" + raw.lower().replace(" ", "") + ".com"
        learn(raw, url, runtime_path)
        return {"kind": "site", "name": raw, "url": url, "learned": True}
    return {"kind": "unknown", "name": phrase}
