"""Yes/no questions before closing an app, locking or shutting down: the answers, and the terminal.

Typed and spoken, with a pretend Windows PC, so nothing is ever closed or shut down.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import pytest

import cli
from neon.config import Settings
from neon.core import build_agent
from neon.core.confirm import parse_yes_no
from neon.pc.mock import FakeWindows
from neon.voice import VoiceSession
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, noise, tone

SPEECH = noise(0.4) + tone(1.2, level=0.1) + noise(2.0)
SHUTDOWN = r"C:\Windows\System32\shutdown.exe"


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes.", "y", "Y", "yeah", "Yep!", "sure", "OK", "okay", "Yes, please.", "go ahead", "do it",
     "Sure, do it.", "of course", "yes close it", "Yes, shut it down."],
)  # fmt: skip
def test_yes(text: str) -> None:
    assert parse_yes_no(text) is True


@pytest.mark.parametrize(
    "text",
    ["no", "No.", "n", "nope", "nah", "No, thank you.", "cancel", "don't", "Don’t do that", "never mind",
     "stop", "not now", "wait"],
)  # fmt: skip
def test_no(text: str) -> None:
    assert parse_yes_no(text) is False


@pytest.mark.parametrize(
    "text",
    [None, "", "  ", "maybe", "banana", "yes no", "no problem, go ahead", "What?", "...",
     "okay so what I actually wanted to ask you about is the weather"],
)  # fmt: skip
def test_unclear(text: str | None) -> None:
    assert parse_yes_no(text) is None


# -- in the terminal -----------------------------------------------------------------------------


def repl(tmp_path: Path, lines: Iterable[str], voice: VoiceSession | None = None) -> tuple[list[str], list[str]]:
    """Run the chat with typed ``lines``; returns (what was printed, the prompts shown)."""
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), voice=voice is not None)
    inputs = iter(lines)
    prompts: list[str] = []
    written: list[str] = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        try:
            return next(inputs)
        except StopIteration:
            raise EOFError from None

    assert cli.run_repl(agent, read=read, write=written.append, voice=voice) == 0
    return written, prompts


def test_typed_yes_locks(tmp_path: Path, fake_pc: FakeWindows) -> None:
    written, prompts = repl(tmp_path, ["lock my laptop", "y", "/exit"])
    assert "Neon> Lock the computer now?" in written
    assert prompts == [cli.PROMPT, cli.CONFIRM_PROMPT, cli.PROMPT]
    assert "Neon> Locked the computer." in written
    assert fake_pc.calls == [("lock",)]


def test_typed_no_does_nothing(tmp_path: Path, fake_pc: FakeWindows) -> None:
    written, _ = repl(tmp_path, ["shut down", "no", "/exit"])
    reply = written.index("Neon> OK, I didn't shut down the computer.")
    assert written[reply - 1] == '  [skill] power {"action": "shutdown"}  (failed)'
    assert fake_pc.commands == []


def test_an_unclear_answer_is_asked_again(tmp_path: Path, fake_pc: FakeWindows) -> None:
    written, prompts = repl(tmp_path, ["restart my computer", "maybe", "", "yes please", "/exit"])
    assert written.count(cli.NOT_UNDERSTOOD) == 2
    assert prompts.count(cli.CONFIRM_PROMPT) == 3
    assert "Neon> Restarting the computer now." in written
    assert fake_pc.commands == [[SHUTDOWN, "/r", "/t", "0"]]


def test_never_a_clear_yes_means_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    written, _ = repl(tmp_path, ["sign out", "hmm", "what", "dunno", "/exit"])
    assert written.count(cli.NOT_UNDERSTOOD) == cli.CONFIRM_ATTEMPTS
    assert "Neon> OK, I didn't sign you out." in written
    assert fake_pc.commands == []


def test_end_of_input_or_ctrl_c_means_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    written, _ = repl(tmp_path, ["lock"])  # the input ends during the question
    assert "Neon> OK, I didn't lock the computer." in written
    assert written[-1] == "Goodbye."

    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"))
    answers = iter(["shut down"])

    def read(prompt: str) -> str:
        if prompt == cli.CONFIRM_PROMPT:
            raise KeyboardInterrupt
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None

    written = []
    cli.run_repl(agent, read=read, write=written.append)
    assert "Neon> OK, I didn't shut down the computer." in written
    assert fake_pc.calls == [] and fake_pc.commands == []


def test_closing_an_app_asks_first(tmp_path: Path, fake_pc: FakeWindows) -> None:
    from neon.pc.apps import CLOSE_SCRIPT, WINDOWS_SCRIPT

    fake_pc.answers[WINDOWS_SCRIPT] = '[{"id": 101, "name": "notepad", "title": "Untitled - Notepad"}]'
    fake_pc.answers[CLOSE_SCRIPT] = "1 1"
    written, _ = repl(tmp_path, ["close notepad", "yes", "/exit"])
    assert "Neon> Close Notepad?" in written
    assert "Neon> Closed Notepad." in written
    assert fake_pc.values() == {"NEON_CLOSE_IDS": "101"}


# -- in voice mode -------------------------------------------------------------------------------------


def voice(recordings: list[bytes], transcripts: list[str]) -> VoiceSession:
    return VoiceSession(FakeMicrophone(recordings), MockSTT(transcripts), MockTTS())


def test_a_spoken_request_is_answered_by_voice(tmp_path: Path, fake_pc: FakeWindows) -> None:
    session = voice([SPEECH, SPEECH], ["Lock my laptop.", "Yes."])
    written, prompts = repl(tmp_path, ["", "/exit"], session)
    assert "  Heard: Lock my laptop." in written
    assert "Neon> Lock the computer now?" in written
    assert "  Heard: Yes." in written  # Neon listened for the answer straight away
    assert "Neon> Locked the computer." in written
    assert prompts == [cli.PROMPT, cli.PROMPT]  # nothing had to be typed
    assert session.tts.spoken == ["Lock the computer now?", "Locked the computer."]  # type: ignore[attr-defined]
    assert fake_pc.calls == [("lock",)]


def test_a_spoken_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    session = voice([SPEECH, SPEECH], ["Shut down the computer.", "No, don't."])
    written, _ = repl(tmp_path, ["", "/exit"], session)
    assert "Neon> OK, I didn't shut down the computer." in written
    assert fake_pc.commands == []


def test_when_the_spoken_answer_is_unclear_it_can_be_typed(tmp_path: Path, fake_pc: FakeWindows) -> None:
    session = voice([SPEECH, SPEECH], ["Lock my laptop.", "Banana."])
    written, prompts = repl(tmp_path, ["", "y", "/exit"], session)
    assert "  Heard: Banana." in written
    assert prompts[1] == cli.CONFIRM_PROMPT_VOICE
    assert "Neon> Locked the computer." in written


def test_pressing_enter_answers_by_voice(tmp_path: Path, fake_pc: FakeWindows) -> None:
    session = voice([SPEECH], ["yes"])
    written, prompts = repl(tmp_path, ["lock my laptop", "", "/exit"], session)  # typed request, spoken answer
    assert prompts == [cli.PROMPT, cli.CONFIRM_PROMPT_VOICE, cli.PROMPT]
    assert "  Heard: yes" in written
    assert "Neon> Locked the computer." in written
    assert session.tts.spoken[0] == "Lock the computer now?"  # type: ignore[attr-defined]


def test_when_nothing_is_heard_the_answer_can_be_typed(tmp_path: Path, fake_pc: FakeWindows) -> None:
    session = voice([SPEECH, noise(6.0)], ["Lock my laptop."])
    written, prompts = repl(tmp_path, ["", "n", "/exit"], session)
    assert any(line.startswith("  I didn't hear") for line in written)  # says why, with the fix
    assert prompts == [cli.PROMPT, cli.CONFIRM_PROMPT_VOICE, cli.PROMPT]
    assert "Neon> OK, I didn't lock the computer." in written
    assert fake_pc.calls == []
