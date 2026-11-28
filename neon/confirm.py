"""Understanding yes/no answers, typed or spoken (English and a little Hinglish)."""

from __future__ import annotations

import re

YES_WORDS = {
    "y", "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed",
    "affirmative", "go", "proceed", "haan", "han", "ha", "haa", "ji", "theek", "thik",
}
YES_PHRASES = ("do it", "go ahead", "go for it", "of course", "please do", "kar do", "kardo")
NO_WORDS = {
    "n", "no", "nope", "nah", "cancel", "stop", "don't", "dont", "not", "never",
    "nahi", "nahin", "mat", "wait", "abort",
}


def is_yes(answer: str) -> bool:
    """True only for a clear yes. Anything unclear, or containing a no, is a no."""
    text = answer.strip().lower()
    if not text:
        return False
    words = re.findall(r"[a-z']+", text)
    if any(word in NO_WORDS for word in words):
        return False
    return any(word in YES_WORDS for word in words) or any(p in text for p in YES_PHRASES)
