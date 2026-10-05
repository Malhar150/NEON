"""The window's sentences: install commands and the status line."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from neon.gui import wording


def test_install_command_names_the_venv_on_windows(tmp_path: Path) -> None:
    executable = tmp_path / ".venv" / "Scripts" / "python.exe"
    command = wording.install_command("voice", executable=str(executable), project_root=tmp_path, windows=True)
    assert command == '.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'


def test_install_command_names_the_venv_elsewhere(tmp_path: Path) -> None:
    executable = tmp_path / ".venv" / "bin" / "python"
    command = wording.install_command("gui", executable=str(executable), project_root=tmp_path, windows=False)
    assert command == '.venv/bin/python -m pip install -e ".[gui]"'


def test_install_command_outside_the_neon_folder(tmp_path: Path) -> None:
    executable = tmp_path / "elsewhere" / "python"
    command = wording.install_command("voice", executable=str(executable), project_root=tmp_path / "NEON")
    assert command == 'python -m pip install -e ".[voice]"'
    assert wording.install_command("voice", executable="", project_root=tmp_path).startswith("python -m pip")


def test_install_command_on_another_drive(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def other_drive(path: str, start: str) -> str:
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(os.path, "relpath", other_drive)
    command = wording.install_command("voice", executable="D:\\py\\python.exe", project_root=tmp_path, windows=True)
    assert command == 'python -m pip install -e ".[voice]"'


def test_install_command_for_this_python() -> None:
    command = wording.install_command("voice")
    assert command.endswith(' -m pip install -e ".[voice]"')


def test_voice_missing_message_has_the_command_on_its_own_line() -> None:
    message = wording.voice_missing_message('.venv\\Scripts\\python.exe -m pip install -e ".[voice]"')
    lines = message.splitlines()
    assert lines[0] == "Voice input needs extra packages. In the NEON folder, run:"
    assert lines[1] == '.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
    assert lines[2] == "Then restart Neon."
    assert wording.short_status(message) == "Voice input needs extra packages."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Thinking…", "Thinking…"),
        (
            "Can't reach Ollama at http://127.0.0.1:11434. Make sure Ollama is installed and running.",
            "Can't reach Ollama at http://127.0.0.1:11434.",
        ),
        ("No microphone was found. Plug one in.", "No microphone was found."),
        ("Is it on? Check the cable.", "Is it on?"),
        ("  spaced\n  out  ", "spaced out"),
    ],
)
def test_short_status_keeps_the_first_sentence(text: str, expected: str) -> None:
    assert wording.short_status(text) == expected


def test_short_status_shortens_a_long_sentence() -> None:
    text = "word " * 60
    short = wording.short_status(text, limit=40)
    assert len(short) <= 40
    assert short.endswith("…")
    assert not short.endswith(" …")


def test_download_status() -> None:
    headline = "Downloading the speech model (first time only, about 145 MB)..."
    assert wording.download_status(headline, 0, 0.2) == "Downloading the speech model (first time only, about 145 MB)…"
    assert wording.download_status(headline, 0, 12.4) == "Downloading the speech model (first time only, about 145 MB)… 12 s"
    assert wording.download_status(headline, 37_400_000, 12.4).endswith("… 37 MB so far")


def test_loading_status_counts_slow_steps() -> None:
    assert wording.loading_status("Loading the speech model…", 2.0) == "Loading the speech model…"
    assert wording.loading_status("Loading the speech model…", 9.6) == "Loading the speech model… (10 s)"


def test_voice_ready_names_the_microphone() -> None:
    text = wording.voice_ready("Microphone Array (Realtek(R) Au (system default)")
    assert text.startswith("Voice input is ready. Microphone: Microphone Array (Realtek(R) Au (system default).")
    assert "NEON_MIC_DEVICE" in text


def test_both_talk_keys_are_named() -> None:
    assert "F2" in wording.WELCOME_WITH_VOICE and "Ctrl+Space" in wording.WELCOME_WITH_VOICE
    assert "F2" in wording.MIC_READY and "F2" in wording.LISTENING
