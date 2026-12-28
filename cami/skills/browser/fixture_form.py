"""Fill the test fixture form: type the name, press Submit (which waits for the owner's OK), done."""
import re

MATCH = r"^http://127\.0\.0\.1:\d+/form\.html"  # only the local fixture site


def steps(goal: str) -> list:
    m = re.search(r"name (?:is )?(\w+)", goal, re.I)
    return [
        {"action": "type", "name": "Name", "text": m.group(1) if m else "Sam"},
        {"action": "click", "name": "Submit"},
        {"action": "done", "say": "I filled in the form and sent it."},
    ]
