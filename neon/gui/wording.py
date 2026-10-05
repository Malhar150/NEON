"""The window's own sentences: status lines, hints, and install commands."""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: The NEON folder (the one with cli.py and pyproject.toml).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

WELCOME = "Hi, I'm Neon. Type a message below and press Enter."
WELCOME_WITH_VOICE = "Hi, I'm Neon. Type a message below, or press Ctrl+Space and talk to me."
MOCK_PROVIDER_NOTE = "Using the offline mock provider: replies are simple rule-based answers."

READY = "Ready. Type a message and press Enter."
READY_WITH_VOICE = "Ready. Type a message, or press Ctrl+Space to talk."
LISTENING = "Listening… press Ctrl+Space when you're done."
UNDERSTANDING = "Working out what you said…"
THINKING = "Thinking…"
SPEAKING = "Speaking…"
VOICE_LOADING = "Getting voice input ready…"
SPEECH_MODEL_LOADING = "Loading the speech model…"

NOTHING_HEARD = "I didn't hear anything. Press Ctrl+Space (or click the mic) and speak, or type a message."
NO_WORDS = "Sorry, I couldn't make out any words. Try again, or type your message."
SPEAKING_OFF = "Replies will only be shown from now on."
CONVERSATION_CLEARED = "Conversation cleared. Your notes are kept."

MIC_READY = "Talk to Neon (Ctrl+Space)"
MIC_LISTENING = "Stop listening and send (Ctrl+Space)"
MIC_BUSY = "Neon is answering. The microphone is ready again in a moment."
MIC_LOADING = "Voice input is getting ready…"


def install_command(
    extra: str,
    *,
    executable: str | None = None,
    project_root: Path | None = None,
    windows: bool | None = None,
) -> str:
    """The pip command that installs an extra into the Python running Neon.

    When Neon runs from a virtual environment inside the NEON folder, the
    command names that environment's Python (``.venv\\Scripts\\python.exe`` on
    Windows), so it works in any PowerShell window opened in the NEON folder,
    activated or not.
    """
    executable = executable if executable is not None else sys.executable
    root = project_root if project_root is not None else PROJECT_ROOT
    windows = sys.platform == "win32" if windows is None else windows
    python = "python"
    if executable:
        try:
            relative = os.path.relpath(executable, root)
        except ValueError:  # another drive on Windows
            relative = ""
        parts = Path(relative).parts
        if parts and parts[0] != os.pardir:
            python = "\\".join(parts) if windows else "/".join(parts)
    return f'{python} -m pip install -e ".[{extra}]"'


def voice_missing_message(command: str | None = None) -> str:
    """Voice input is off because the voice extra is not installed: how to install it."""
    command = command if command is not None else install_command("voice")
    return f"Voice input needs extra packages. In the NEON folder, run:\n{command}\nThen restart Neon."


def short_status(text: str, limit: int = 96) -> str:
    """The first sentence of a message, short enough for the status line."""
    text = " ".join(text.split())
    for end in (". ", "! ", "? "):
        index = text.find(end)
        if 0 < index < len(text):
            text = text[: index + 1]
            break
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:.")
    return f"{cut}…"
