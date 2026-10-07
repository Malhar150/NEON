"""The terminal chat in voice mode, with fake audio, MockSTT, MockTTS and MockProvider."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Iterable

import pytest

import cli
from neon.config import Settings
from neon.core import DEFAULT_SYSTEM_PROMPT, VOICE_PROMPT_ADDITION, build_agent
from neon.llm import MockProvider
from neon.voice import VoiceSession
from neon.voice import check as check_module
from neon.voice.audio import ListenSettings
from neon.voice.errors import MISSING_EXTRA_MESSAGE, VoiceError
from neon.voice.microphone import MicrophoneInfo
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, Take, Transcript, noise, tone
from neon.voice.session import HEARD_PREFIX, LISTENING
from neon.voice.tts import TextToSpeech
from tests.conftest import ROOT

SPEECH = noise(0.4) + tone(1.2, level=0.1) + noise(2.0)


class VoiceParts:
    """The fakes behind ``--voice`` in these tests."""

    def __init__(
        self,
        recordings: Iterable[Take] = (),
        transcripts: Iterable[Transcript] = (),
        *,
        stt: MockSTT | None = None,
        tts: TextToSpeech | None = None,
        settings: ListenSettings | None = None,
    ) -> None:
        self.microphone = FakeMicrophone(recordings)
        self.stt = stt if stt is not None else MockSTT(transcripts)
        self.tts = tts if tts is not None else MockTTS()
        self.provider = MockProvider()
        self.settings = settings
        self.sessions: list[Settings] = []

    def session(self, settings: Settings) -> VoiceSession:
        self.sessions.append(settings)
        return VoiceSession(self.microphone, self.stt, self.tts, self.settings)


def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    lines: list[str],
    *args: str,
    parts: VoiceParts | None = None,
) -> tuple[int, str, str]:
    """Run ``cli.main`` with typed ``lines`` on stdin and the mock provider."""
    if parts is not None:
        monkeypatch.setattr(cli, "create_voice_session", parts.session)
        monkeypatch.setattr(cli, "create_provider", lambda settings: parts.provider)
    monkeypatch.setenv("NEON_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(line + "\n" for line in lines)))
    code = cli.main(["--env-file", str(tmp_path / "missing.env"), "--provider", "mock", *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def hide_voice_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the optional voice packages look uninstalled (even where they are installed)."""
    for module in ("faster_whisper", "sounddevice", "numpy"):
        monkeypatch.setitem(sys.modules, module, None)


# -- push-to-talk, end to end ------------------------------------------------------


def test_push_to_talk_end_to_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, fixed_now: datetime
) -> None:
    parts = VoiceParts(
        [SPEECH, SPEECH, SPEECH],
        ["What time is it?", "Add a note call mom tomorrow.", "List my notes."],
    )
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        tmp_path,
        ["", "", "calculate 6*7", "", "/exit"],
        "--voice",
        parts=parts,
    )
    assert code == 0, err
    assert err == ""
    assert "NEON v0.5.0 (voice mode)" in out
    assert "Using the offline mock provider" in out
    assert "Speech recognition: mock (scripted) | Voice: mock | Microphone: fake microphone" in out
    assert "Loading the speech model scripted..." in out
    assert cli.VOICE_HINT in out
    assert out.count(LISTENING) == 3

    # Spoken requests are shown, answered, printed and spoken; typing still works.
    assert f"{HEARD_PREFIX}What time is it?" in out
    assert "Neon> It is Sunday, 4 October 2026, 18:30 local time" in out
    assert f"{HEARD_PREFIX}Add a note call mom tomorrow." in out
    assert '  [skill] add_note {"text": "call mom tomorrow."}' in out
    assert '  [skill] calculator {"expression": "6*7"}' in out
    assert "Neon> 6*7 = 42" in out
    assert f"{HEARD_PREFIX}List my notes." in out
    assert "1. call mom tomorrow. (added " in out
    assert out.rstrip().endswith("Goodbye.")
    assert "Traceback" not in out + err

    spoken = parts.tts.spoken  # type: ignore[attr-defined]
    assert len(spoken) == 4
    assert spoken[0].startswith("It is Sunday, 4 October 2026, 18:30 local time")
    assert spoken[1] == "Saved note #1: call mom tomorrow."
    assert spoken[2] == "6 times 7 = 42."  # read aloud naturally
    assert spoken[3].startswith("You have 1 note: call mom tomorrow. (added ")  # list markers are not read out

    # Every recording reached the recognizer, at 16 kHz.
    assert [rate for _, rate in parts.stt.calls] == [16000] * 3
    assert parts.stt.loaded
    assert all(stream.closed for stream in parts.microphone.streams)

    # In voice mode the model is asked for short replies that read well aloud.
    system_prompt = parts.provider.calls[0][0][0]["content"]
    assert system_prompt == f"{DEFAULT_SYSTEM_PROMPT}\n\n{VOICE_PROMPT_ADDITION}"

    notes = json.loads((tmp_path / "data" / "notes.json").read_text(encoding="utf-8"))
    assert [note["text"] for note in notes["notes"]] == ["call mom tomorrow."]


def test_voice_mode_help_mentions_push_to_talk(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, ["/help", "/exit"], "--voice", parts=VoiceParts())
    assert code == 0
    assert "  Enter   Talk: press Enter on an empty line, then speak" in out


def test_text_mode_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    parts = VoiceParts()
    monkeypatch.setattr(cli, "create_voice_session", lambda settings: pytest.fail("voice used in text mode"))
    monkeypatch.setattr(cli, "create_provider", lambda settings: parts.provider)
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, ["", "   ", "/help", "calculate 2+2", "/exit"])
    assert code == 0
    assert "NEON v0.5.0 (text mode)" in out
    assert LISTENING not in out
    assert "Talk: press Enter" not in out
    assert "Neon> 2+2 = 4" in out
    assert parts.provider.calls[0][0][0]["content"] == DEFAULT_SYSTEM_PROMPT


def test_nothing_heard_then_typing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    parts = VoiceParts([noise(8.0)])
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, ["", "calculate 1+1", "/exit"], "--voice", parts=parts)
    assert code == 0
    assert "  I didn't hear you speak: the loudest sound was 0.00" in out
    assert "Neon listened to: fake microphone." in out
    log_file = tmp_path / "data" / "neon.log"
    assert f"Details are saved in {log_file}." in out
    assert "Recorded 5.0 s from fake microphone: no speech" in log_file.read_text(encoding="utf-8")
    assert parts.stt.calls == []
    assert "Neon> 1+1 = 2" in out
    assert parts.tts.spoken == ["1+1 = 2."]  # type: ignore[attr-defined]


def test_long_requests_stop_at_the_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    parts = VoiceParts([tone(30.0)], ["calculate 2*21"], settings=ListenSettings(max_seconds=15.0))
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, ["", "/exit"], "--voice", parts=parts)
    assert code == 0
    assert "(Stopped listening at the 15-second limit." in out
    pcm_bytes, rate = parts.stt.calls[0]
    assert pcm_bytes / 2 / rate == pytest.approx(15.0, abs=0.05)
    assert "Neon> 2*21 = 42" in out


# -- the voice extra is missing ------------------------------------------------------


def test_missing_voice_extra_is_one_clear_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    hide_voice_packages(monkeypatch)
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["hello"], "--voice")
    assert code == 1
    assert err == MISSING_EXTRA_MESSAGE + "\n"
    assert 'python -m pip install -e ".[voice]"' in err
    assert out == ""


def test_missing_voice_extra_with_debug(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    hide_voice_packages(monkeypatch)
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice", "--debug")
    assert code == 1
    assert err.strip() == MISSING_EXTRA_MESSAGE


def test_missing_sounddevice_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", ModuleType("faster_whisper"))
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice")
    assert code == 1
    assert err.strip() == MISSING_EXTRA_MESSAGE


def test_missing_voice_extra_as_a_subprocess(tmp_path: Path) -> None:
    """``python cli.py --voice`` without the extra: one line, exit code 1, no traceback."""
    cli_path = str(ROOT / "cli.py")
    script = "\n".join(
        [
            "import runpy, sys",
            f"sys.path.insert(0, {str(ROOT)!r})",
            "for name in ('faster_whisper', 'sounddevice', 'numpy'):",
            "    sys.modules[name] = None",
            f"sys.argv = [{cli_path!r}, '--voice', '--env-file', {str(tmp_path / 'missing.env')!r}]",
            f"runpy.run_path({cli_path!r}, run_name='__main__')",
        ]
    )
    env = {
        **os.environ,
        "NEON_PROVIDER": "mock",
        "NEON_DATA_DIR": str(tmp_path / "data"),
        "PYTHONIOENCODING": "utf-8",
    }
    completed = subprocess.run(
        [sys.executable, "-c", script],
        input="hello\n/exit\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    assert completed.returncode == 1
    assert completed.stderr.strip() == MISSING_EXTRA_MESSAGE
    assert completed.stdout == ""


# -- other start-up problems ---------------------------------------------------------


def test_speech_model_download_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    failure = VoiceError("Could not download the speech model base.en (offline).")
    parts = VoiceParts(stt=MockSTT(load_error=failure))
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["hello"], "--voice", parts=parts)
    assert code == 1
    assert "Loading the speech model scripted..." in out
    assert err.strip() == (
        "Could not start voice mode: Could not download the speech model base.en (offline). "
        f"Details are saved in {tmp_path / 'data' / 'neon.log'}."
    )
    assert "Traceback" not in out + err
    assert "Traceback" in (tmp_path / "data" / "neon.log").read_text(encoding="utf-8")


def test_unexpected_voice_setup_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def broken(settings: Settings) -> VoiceSession:
        raise RuntimeError("audio driver crashed")

    monkeypatch.setattr(cli, "create_voice_session", broken)
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice")
    assert code == 1
    log_file = tmp_path / "data" / "neon.log"
    assert err.strip() == f"Could not start voice mode: audio driver crashed Details are saved in {log_file}."
    assert "RuntimeError: audio driver crashed" in log_file.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="audio driver crashed"):
        run_cli(monkeypatch, capsys, tmp_path, [], "--voice", "--debug")


def test_ctrl_c_while_loading_the_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    parts = VoiceParts(stt=MockSTT(load_error=KeyboardInterrupt()))
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, [], "--voice", parts=parts)
    assert code == 0
    assert out.rstrip().endswith("Goodbye.")


def test_voice_options_are_exclusive(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        cli.main(["--voice", "--voice-check"])
    assert info.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


# -- the voice loop keeps going whatever happens ------------------------------------------


class ExplodingTTS(TextToSpeech):
    name = "exploding"

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def speak(self, text: str) -> None:
        raise self.error


def repl(tmp_path: Path, voice: VoiceSession, lines: list[str], provider: MockProvider | None = None) -> list[str]:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path), provider=provider, voice=True)
    inputs = iter(lines)
    written: list[str] = []
    assert cli.run_repl(agent, read=lambda prompt: next(inputs), write=written.append, voice=voice) == 0
    return written


def test_listening_errors_keep_the_chat_alive(tmp_path: Path) -> None:
    voice = VoiceSession(FakeMicrophone([OSError("device vanished"), SPEECH]), MockSTT(["calculate 3*3"]), MockTTS())
    written = repl(tmp_path, voice, ["", "", "/exit"])
    assert "  Sorry, voice input failed: device vanished" in written
    assert "Neon> 3*3 = 9" in written


def test_ctrl_c_while_listening_cancels_only_that_turn(tmp_path: Path) -> None:
    voice = VoiceSession(FakeMicrophone([KeyboardInterrupt(), SPEECH]), MockSTT(["calculate 2+5"]), MockTTS())
    written = repl(tmp_path, voice, ["", "", "/exit"])
    assert "  (stopped listening)" in written
    assert "Neon> 2+5 = 7" in written
    assert written[-1] == "Goodbye."


def test_ctrl_c_while_speaking_cancels_only_the_speech(tmp_path: Path) -> None:
    voice = VoiceSession(FakeMicrophone(), MockSTT(), ExplodingTTS(KeyboardInterrupt()))
    written = repl(tmp_path, voice, ["calculate 1+2", "calculate 2+2", "/exit"])
    assert written.count("  (stopped speaking)") == 2
    assert "Neon> 2+2 = 4" in written


def test_unexpected_speaking_errors_keep_the_chat_alive(tmp_path: Path) -> None:
    voice = VoiceSession(FakeMicrophone(), MockSTT(), ExplodingTTS(RuntimeError("no audio device")))
    written = repl(tmp_path, voice, ["calculate 1+2", "/exit"])
    assert "Neon> 1+2 = 3" in written
    assert "  Sorry, speaking failed: no audio device" in written


def test_model_errors_are_spoken_too(tmp_path: Path) -> None:
    tts = MockTTS()
    voice = VoiceSession(FakeMicrophone(), MockSTT(), tts)
    written = repl(tmp_path, voice, ["hello", "/exit"], provider=MockProvider([RuntimeError("kaboom")]))
    assert "Neon> Sorry, something went wrong: kaboom" in written
    assert tts.spoken == ["Sorry, something went wrong: kaboom."]


def test_ctrl_c_at_the_prompt_exits_voice_mode(tmp_path: Path) -> None:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path), voice=True)
    voice = VoiceSession(FakeMicrophone(), MockSTT(), MockTTS())

    def read(prompt: str) -> str:
        raise KeyboardInterrupt

    written: list[str] = []
    assert cli.run_repl(agent, read=read, write=written.append, voice=voice) == 0
    assert written[-1] == "Goodbye."


# -- python cli.py --voice-check --------------------------------------------------------


def fake_check_parts(monkeypatch: pytest.MonkeyPatch, tts: TextToSpeech) -> None:
    mics = [MicrophoneInfo(1, "Microphone Array (Realtek(R) Au", "MME", True)]
    monkeypatch.setattr(check_module, "voice_package_versions", lambda: ["faster-whisper 1.2.1"])
    monkeypatch.setattr(check_module, "list_microphones", lambda: mics)
    monkeypatch.setattr(check_module, "SoundDeviceMicrophone", lambda device: FakeMicrophone([SPEECH]))
    monkeypatch.setattr(check_module, "FasterWhisperSTT", lambda model, **options: MockSTT(["Testing one two three."]))
    monkeypatch.setattr(check_module, "create_tts", lambda voice: tts)


def test_voice_check_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    tts = MockTTS()
    fake_check_parts(monkeypatch, tts)
    monkeypatch.setattr(cli, "build_agent", lambda *args, **kwargs: pytest.fail("the check needs no agent"))
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice-check")
    assert code == 0, out
    assert err == ""
    lines = out.splitlines()
    assert lines[0] == "NEON voice check"
    assert [line[:4] for line in lines if line[:4] in ("PASS", "FAIL", "SKIP")] == ["PASS"] * 6 + ["SKIP"]
    assert "SKIP  Language model (NEON_PROVIDER=mock uses the offline mock provider)" in lines
    assert "PASS  Microphones: 1 found" in lines
    assert "      1: Microphone Array (Realtek(R) Au (default)" in lines
    assert 'PASS  Heard: "Testing one two three."' in lines
    assert lines[-1] == "All checks passed. Start voice mode with: python cli.py --voice"
    assert tts.spoken == ["NEON voice check"]


def test_voice_check_without_the_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    hide_voice_packages(monkeypatch)
    tts = MockTTS()
    monkeypatch.setattr(check_module, "create_tts", lambda voice: tts)
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice-check")
    assert code == 1
    assert "Traceback" not in out + err
    lines = out.splitlines()
    assert "FAIL  Voice packages are not ready" in lines
    assert f"      Fix: {MISSING_EXTRA_MESSAGE}" in lines
    assert 'PASS  Speaker: said "NEON voice check" with mock' in lines
    for line in lines:
        assert line.startswith(("NEON voice check", "Settings:", "PASS", "FAIL", "SKIP", "      ", "1 check failed"))


def test_ctrl_c_during_the_voice_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def interrupted(settings: Settings) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_voice_check", interrupted)
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, [], "--voice-check")
    assert code == 1
    assert out.rstrip().endswith("Voice check cancelled.")


def test_voice_check_reports_configuration_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("NEON_STT_MODEL", "huge")
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, [], "--voice-check")
    assert code == 2
    assert "Configuration error: NEON_STT_MODEL must be one of:" in err
