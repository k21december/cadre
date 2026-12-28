"""Cami: the assistant that takes every request and hands it to the right agent."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CADRE = ROOT.parent                       # the repo root: klaus/, karen/ and jarvis/ sit next to cami/
DATA = ROOT / "data"
RUNTIME = DATA / "runtime"
WORKSPACE = Path(os.environ.get("CADRE_WORKSPACE", CADRE))       # where Claude Code runs and your rules files live
PROJECTS = Path(os.environ.get("CADRE_PROJECTS", WORKSPACE / "projects"))
CONFIG = Path(os.environ.get("CADRE_CONFIG", WORKSPACE / "config.json"))   # see config.example.json
KAREN, KLAUS = CADRE / "karen", CADRE / "klaus"

# The Jarvis bridge (grok.py, relay.py) is part of this package but lives in ../jarvis with the rest of Jarvis's code.
__path__.append(str(CADRE / "jarvis"))
