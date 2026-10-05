"""Understanding the answer to a yes/no question, typed or spoken.

Skills that change something big (closing an app, shutting down) ask first.
:func:`parse_yes_no` turns the user's answer into True (yes), False (no) or
None (unclear). Only a clear yes counts as yes: "yes but no", "maybe" or an
unrelated sentence are unclear, and the terminal and the window then ask again
or take it as a no, so nothing is ever done by mistake.
"""

from __future__ import annotations

import re

YES_WORDS = frozenset(
    {"yes", "y", "yeah", "yea", "yep", "yup", "ya", "sure", "ok", "okay", "confirm", "confirmed",
     "absolutely", "definitely", "affirmative", "correct", "right", "certainly", "proceed"}
)  # fmt: skip
YES_PHRASES = ("go ahead", "do it", "of course", "please do", "sounds good", "all right", "alright")
NO_WORDS = frozenset(
    {"no", "n", "nope", "nah", "cancel", "stop", "abort", "don't", "dont", "not", "never", "negative", "wait"}
)  # fmt: skip
NO_PHRASES = ("never mind", "nevermind", "no thanks", "hold on", "not now")


def parse_yes_no(text: str | None) -> bool | None:
    """True for a clear yes, False for a clear no, None when the answer is unclear."""
    if not text:
        return None
    flat = " ".join(re.sub(r"[^\w']+", " ", text.lower().replace("’", "'")).split())
    if not flat:
        return None
    words = flat.split()
    padded = f" {flat} "
    said_no = any(word in NO_WORDS for word in words) or any(f" {phrase} " in padded for phrase in NO_PHRASES)
    said_yes = any(word in YES_WORDS for word in words) or any(f" {phrase} " in padded for phrase in YES_PHRASES)
    if said_no and not said_yes:
        return False
    if said_yes and not said_no and len(words) <= 6:
        return True
    return None
