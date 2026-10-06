"""The window's own sentences: status lines, hints, and install commands."""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: The NEON folder (the one with cli.py and pyproject.toml).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: The keys that start and stop listening. F2 works even where Windows uses
#: Ctrl+Space to switch the input language.
TALK_KEYS = "F2 or Ctrl+Space"

WELCOME = "Hi, I'm Neon. Type a message below and press Enter."
WELCOME_WITH_VOICE = f"Hi, I'm Neon. Type a message below, or press {TALK_KEYS} (or click the mic) and talk to me."
MOCK_PROVIDER_NOTE = "Using the offline mock provider: replies are simple rule-based answers."

READY = "Ready. Type a message and press Enter."
READY_WITH_VOICE = f"Ready. Type a message, or press {TALK_KEYS} to talk."
LISTENING = "Listening… press F2 when you're done."
UNDERSTANDING = "Working out what you said…"
THINKING = "Thinking…"
SPEAKING = "Speaking…"
VOICE_LOADING = "Getting voice input ready…"
SPEECH_MODEL_LOADING = "Loading the speech model…"
DOWNLOAD_NOTE = "Voice input is ready when it finishes. You can type in the meantime."

NO_WORDS = "Sorry, I couldn't make out any words. Try again, or type your message."
SPEAKING_OFF = "Replies will only be shown from now on."
CONVERSATION_CLEARED = "Conversation cleared. Your notes are kept."

YES = "Yes"
NO = "No"
ANSWER_PLEASE = "Waiting for your answer: Yes or No."
SAY_YES_OR_NO = "Listening… say yes or no."
ANSWER_YES_OR_NO = "Please answer yes or no (or click Yes or No)."
NO_ANSWER = "No answer, so I took that as a no."

MIC_READY = f"Talk to Neon ({TALK_KEYS})"
MIC_LISTENING = f"Stop listening and send ({TALK_KEYS})"
MIC_BUSY = "Neon is answering. The microphone is ready again in a moment."
MIC_LOADING = "Voice input is getting ready…"


def voice_ready(microphone: str) -> str:
    """Voice input works: which microphone it listens to, and how to pick another."""
    return (
        f"Voice input is ready. Microphone: {microphone}. "
        "To use another one, set NEON_MIC_DEVICE in .env (python cli.py --voice-check lists them)."
    )


def download_status(headline: str, done: int, seconds: float) -> str:
    """The status line while the speech model downloads: how far it has got."""
    headline = headline.strip().rstrip(".…") + "…"
    if done >= 1_000_000:
        return f"{headline} {done / 1_000_000:.0f} MB so far"
    if seconds >= 1:
        return f"{headline} {seconds:.0f} s"
    return headline


def loading_status(text: str, seconds: float) -> str:
    """A loading step, with the time it has taken once that is more than a few seconds."""
    return f"{text} ({seconds:.0f} s)" if seconds >= 5 else text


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
