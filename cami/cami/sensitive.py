"""One word list for 'this changes the world, ask first'. Reused by the router (phase 1),
the runner gate (phase 2) and browser click gate (phase 3)."""
import re

SENSITIVE_WORDS = ("submit", "send", "email", "post", "push", "delete", "remove", "pay", "buy",
                   "order", "purchase", "apply", "approve")
# Whole words only: "applied", "emailed" in a question about status are matched via their own stems below,
# but "apply"/"approve" must not fire on "applied"/"approved" (past tense = reading state, e.g. "mark applied").
_RE = re.compile(r"\b(" + "|".join(SENSITIVE_WORDS) + r")(s|es|ing)?\b", re.I)
# Leading verbs that only read; a sensitive word after them is an object, not a command.
READ_PREFIXES = re.compile(r"^\s*(what'?s|what is|how|show|open|status|thread|where|when|did|is|are|search|find)\b", re.I)
# ...unless a second command is chained on: "show thread 4 and delete it" still asks.
_CHAINED = re.compile(r"\b(and|then)\b.*\b(" + "|".join(SENSITIVE_WORDS) + r")\b", re.I)


def sensitive_word(text: str) -> str | None:
    """Return the first sensitive word in text, or None."""
    m = _RE.search(text)
    return m.group(1).lower() if m else None


def is_sensitive(text: str) -> bool:
    """True if text asks to do something that submits/sends/deletes/buys. Reads pass through."""
    return bool(sensitive_word(text)) and (not READ_PREFIXES.match(text) or bool(_CHAINED.search(text)))


# Browser clicks (phase 3): the same list plus checkout/confirm, which only make sense on a page.
CLICK_WORDS = SENSITIVE_WORDS + ("checkout", "confirm")
_CLICK_RE = re.compile(r"\b(" + "|".join(CLICK_WORDS) + r")(s|es|ed|ing)?\b", re.I)


def click_word(*texts: str) -> str | None:
    """First sensitive word in a click target's text, role, form action or URL, or None."""
    m = _CLICK_RE.search(" ".join(t or "" for t in texts).replace("_", " ").replace("-", " ").replace("/", " "))
    return m.group(1).lower() if m else None
