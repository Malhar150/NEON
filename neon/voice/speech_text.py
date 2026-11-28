"""Turn a chat reply into something that sounds right when read aloud."""

from __future__ import annotations

import re

_URL = re.compile(r"https?://\S+|www\.\S+")
_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.MULTILINE)
_SYMBOLS = re.compile(r"[*_`~|>#]+")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")


def clean_for_speech(text: str, max_chars: int = 600) -> str:
    """Strip markdown, links, code and emoji; keep it short enough to listen to."""
    spoken = _CODE_BLOCK.sub(" I've put the code on screen. ", text)
    spoken = _MD_LINK.sub(r"\1", spoken)
    spoken = _URL.sub("the link on screen", spoken)
    spoken = _HEADING.sub("", spoken)
    spoken = _BULLET.sub("", spoken)
    spoken = _SYMBOLS.sub("", spoken)
    spoken = _EMOJI.sub("", spoken)
    lines = [line.strip() for line in spoken.splitlines() if line.strip()]
    spoken = ". ".join(line.rstrip(".") for line in lines) if len(lines) > 1 else " ".join(lines)
    spoken = re.sub(r"\s+", " ", spoken).strip()
    if len(spoken) > max_chars:
        cut = spoken[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        spoken = (cut[: end + 1] if end > max_chars // 3 else cut.rsplit(" ", 1)[0] + ".")
        spoken += " The rest is on screen."
    return spoken
