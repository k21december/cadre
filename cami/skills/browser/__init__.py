"""Scripted browser skills: the cheapest path, tried before Claude picks anything.

Each module here has MATCH (a regex tried on the start URL and the goal) and steps(goal) -> list of
action dicts. Steps name elements by their label ("name": "Submit") because element numbers change per page.
"""
import importlib
import pkgutil
import re


def steps_for(goal: str, url: str) -> list:
    """Steps from the first skill whose MATCH fits the URL or goal, else [] (Claude picks)."""
    for mod in pkgutil.iter_modules(__path__):
        skill = importlib.import_module(f"{__name__}.{mod.name}")
        if re.search(skill.MATCH, url) or re.search(skill.MATCH, goal):
            return list(skill.steps(goal))
    return []
