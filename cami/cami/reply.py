"""The one shape every Cami answer takes, whatever tool produced it."""
import json
from dataclasses import asdict, dataclass


@dataclass
class Reply:
    say: str                       # spoken aloud by the HUD: 1-3 plain sentences
    show: str = ""                 # optional longer text rendered on screen
    action: dict | None = None     # e.g. {"open": url}, {"open_app": name}, {"grok": text}, {"runner": text}
    task_id: str | None = None
    needs_approval: bool = False   # True = nothing ran; waits for the owner's tap

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)
