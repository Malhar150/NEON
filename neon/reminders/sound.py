"""A short sound when a reminder goes off in the window."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)


def play_chime() -> None:
    """Play Windows' notification sound (it plays in the background). Does nothing elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:  # noqa: BLE001 - a missing sound must never stop a reminder
        log.debug("Could not play the reminder sound", exc_info=True)
