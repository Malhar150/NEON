"""Text-to-speech: Windows speech via PowerShell, say/espeak, the fallbacks and MockTTS.

subprocess.run is replaced by a fake, so no voice is ever actually started.
"""

from __future__ import annotations

import base64
import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neon.config import VoiceSettings
from neon.voice import tts as tts_module
from neon.voice.errors import VoiceError
from neon.voice.mock import MockTTS
from neon.voice.tts import (
    ON_SCREEN_NOTE,
    CommandSpeech,
    SilentSpeech,
    WindowsSpeech,
    create_tts,
    find_powershell,
    speakable_text,
)

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


class FakeRun:
    """Records subprocess.run calls and replays prepared results."""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, kwargs))
        result = self.results.pop(0) if self.results else (0, "", "")
        if isinstance(result, BaseException):
            raise result
        code, out, err = result
        return subprocess.CompletedProcess(command, code, out, err)


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> FakeRun:
    fake = FakeRun()
    monkeypatch.setattr(tts_module.subprocess, "run", fake)
    return fake


def decoded_script(command: list[str]) -> str:
    return base64.b64decode(command[command.index("-EncodedCommand") + 1]).decode("utf-16-le")


# -- Windows ---------------------------------------------------------------------


def test_windows_speech_passes_the_text_safely(fake_run: FakeRun) -> None:
    text = "Hello 'Malhar'; $(Remove-Item C:\\) \"quoted\" ☕"
    WindowsSpeech(POWERSHELL, voice="Zira", rate=2).speak(text)
    command, options = fake_run.calls[0]
    assert command[:5] == [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    script = decoded_script(command)
    assert "Add-Type -AssemblyName System.Speech" in script
    assert "$synth.Speak($env:NEON_TTS_TEXT)" in script
    # The reply never becomes part of the command or the script.
    assert all("Malhar" not in part for part in command)
    assert "Malhar" not in script
    env = options["env"]
    assert (env["NEON_TTS_TEXT"], env["NEON_TTS_VOICE"], env["NEON_TTS_RATE"]) == (text, "Zira", "2")
    assert "PATH" in env or "Path" in env  # the normal environment is kept
    assert options["stdin"] is subprocess.DEVNULL
    assert options["timeout"] >= 30


def test_windows_script_is_balanced() -> None:
    for script in (tts_module._SPEAK_SCRIPT, tts_module._VOICES_SCRIPT):
        for opening, closing in ("{}", "()", "[]"):
            assert script.count(opening) == script.count(closing)
        assert "exit 1" in script


def test_windows_speech_skips_empty_text(fake_run: FakeRun) -> None:
    WindowsSpeech(POWERSHELL).speak("   ")
    assert fake_run.calls == []


def test_windows_speech_rate_is_clamped() -> None:
    assert WindowsSpeech(POWERSHELL, rate=50).rate == 10
    assert WindowsSpeech(POWERSHELL, rate=-50).rate == -10


def test_windows_speech_failure_is_explained(fake_run: FakeRun) -> None:
    fake_run.results = [
        (1, "", '#< CLIXML\n<Objs Version="1.1.0.1"><Obj S="progress"></Obj></Objs>\nNo audio output device is available.\n')
    ]
    with pytest.raises(VoiceError) as info:
        WindowsSpeech(POWERSHELL).speak("hi")
    message = str(info.value)
    assert message.startswith("Windows could not speak (No audio output device is available.)")
    assert "CLIXML" not in message
    assert "speaker or headphones" in message


def test_windows_speech_failure_without_details(fake_run: FakeRun) -> None:
    fake_run.results = [(5, "", "")]
    with pytest.raises(VoiceError, match="exit code 5"):
        WindowsSpeech(POWERSHELL).speak("hi")


def test_windows_voice_warning_is_logged_once(fake_run: FakeRun, caplog: pytest.LogCaptureFixture) -> None:
    warning = "No Windows voice matches NEON_TTS_VOICE=Jarvis; using the default voice."
    fake_run.results = [(0, "", warning), (0, "", warning)]
    speech = WindowsSpeech(POWERSHELL, voice="Jarvis")
    with caplog.at_level(logging.WARNING):
        speech.speak("one")
        speech.speak("two")
    assert caplog.text.count("No Windows voice matches") == 1


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (subprocess.TimeoutExpired("powershell", 30), "took too long"),
        (FileNotFoundError("powershell.exe"), "was not found"),
        (PermissionError("blocked by policy"), "Could not start the speech program"),
    ],
)
def test_windows_speech_process_errors(fake_run: FakeRun, error: BaseException, message: str) -> None:
    fake_run.results = [error]
    with pytest.raises(VoiceError, match=message):
        WindowsSpeech(POWERSHELL).speak("hi")


def test_windows_voices(fake_run: FakeRun) -> None:
    fake_run.results = [(0, "Microsoft David Desktop\r\nMicrosoft Zira Desktop\r\n\r\n", "")]
    speech = WindowsSpeech(POWERSHELL)
    assert speech.voices() == ["Microsoft David Desktop", "Microsoft Zira Desktop"]
    assert "GetInstalledVoices" in decoded_script(fake_run.calls[0][0])
    fake_run.results = [(1, "", "broken"), FileNotFoundError("gone")]
    assert speech.voices() == []
    assert speech.voices() == []


def test_windows_speech_description() -> None:
    assert WindowsSpeech(POWERSHELL).describe() == "Windows speech"
    assert WindowsSpeech(POWERSHELL, voice="David").describe() == "Windows speech (David)"


# -- macOS and Linux --------------------------------------------------------------


def test_say_command(fake_run: FakeRun) -> None:
    speech = CommandSpeech("/usr/bin/say", voice="Daniel", rate=3)
    speech.speak("Hello there")
    command, options = fake_run.calls[0]
    assert command == ["/usr/bin/say", "-v", "Daniel", "-r", str(round(175 * 1.08**3))]
    assert options["input"] == "Hello there"
    assert speech.describe() == "say (Daniel)"
    assert CommandSpeech("say").command() == ["say"]


def test_espeak_command(fake_run: FakeRun) -> None:
    speech = CommandSpeech("/usr/bin/espeak-ng", rate=-2)
    speech.speak("-starts with a dash")
    command, options = fake_run.calls[0]
    assert command == ["/usr/bin/espeak-ng", "--stdin", "-s", str(round(175 * 1.08**-2))]
    assert options["input"] == "-starts with a dash"
    assert CommandSpeech("espeak", voice="en-us").command() == ["espeak", "--stdin", "-v", "en-us"]
    assert speech.describe() == "espeak-ng"


def test_command_speech_failure(fake_run: FakeRun) -> None:
    fake_run.results = [(1, "", "ALSA lib pcm.c: Unknown PCM default\n")]
    with pytest.raises(VoiceError, match="espeak-ng could not speak .ALSA lib pcm.c"):
        CommandSpeech("espeak-ng").speak("hi")
    CommandSpeech("espeak-ng").speak("")
    assert len(fake_run.calls) == 1


# -- choosing a voice ----------------------------------------------------------------


def test_tts_off(monkeypatch: pytest.MonkeyPatch) -> None:
    speech = create_tts(VoiceSettings(tts="off"))
    assert isinstance(speech, SilentSpeech)
    assert not speech.available
    assert speech.describe() == "off (NEON_TTS=off)"
    speech.speak("nothing happens")


def test_windows_is_chosen_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts_module.sys, "platform", "win32")
    monkeypatch.setattr(tts_module, "find_powershell", lambda: POWERSHELL)
    speech = create_tts(VoiceSettings(tts_voice="Zira", tts_rate=-3))
    assert isinstance(speech, WindowsSpeech)
    assert (speech.powershell, speech.voice, speech.rate) == (POWERSHELL, "Zira", -3)


def test_windows_without_powershell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts_module.sys, "platform", "win32")
    monkeypatch.setattr(tts_module, "find_powershell", lambda: None)
    speech = create_tts(VoiceSettings())
    assert isinstance(speech, SilentSpeech)
    assert "PowerShell" in speech.describe()


@pytest.mark.parametrize(
    ("platform", "installed", "expected"),
    [
        ("darwin", {"say"}, "say"),
        ("linux", {"espeak-ng", "espeak"}, "espeak-ng"),
        ("linux", {"espeak"}, "espeak"),
    ],
)
def test_other_platforms(monkeypatch: pytest.MonkeyPatch, platform: str, installed: set[str], expected: str) -> None:
    monkeypatch.setattr(tts_module.sys, "platform", platform)
    monkeypatch.setattr(tts_module.shutil, "which", lambda name: f"/usr/bin/{name}" if name in installed else None)
    speech = create_tts(VoiceSettings())
    assert isinstance(speech, CommandSpeech)
    assert speech.name == expected


def test_no_voice_available_means_print_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts_module.sys, "platform", "linux")
    monkeypatch.setattr(tts_module.shutil, "which", lambda name: None)
    speech = create_tts(VoiceSettings())
    assert isinstance(speech, SilentSpeech)
    assert "espeak-ng" in speech.describe()


def test_find_powershell(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert find_powershell() == str(exe)

    monkeypatch.setenv("SystemRoot", str(tmp_path / "nowhere"))
    monkeypatch.setattr(tts_module.shutil, "which", lambda name: r"D:\tools\powershell.exe" if name == "powershell.exe" else None)
    assert find_powershell() == r"D:\tools\powershell.exe"
    monkeypatch.setattr(tts_module.shutil, "which", lambda name: None)
    assert find_powershell() is None


# -- what gets spoken -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "spoken"),
    [
        ("It is 6:30 pm.", "It is 6:30 pm."),
        ("Saved note #1: call mom tomorrow", "Saved note #1: call mom tomorrow."),
        ("**Black holes** are regions where *gravity* wins.", "Black holes are regions where gravity wins."),
        ("# Notes\n- buy milk\n- call mom\n1. first\n2) second", "Notes. buy milk. call mom. first. second."),
        ("Run `python cli.py` now.", "Run python cli.py now."),
        ("See [the docs](https://example.com/x) or https://example.com.", "See the docs or a link on screen."),
        ("Here:\n```python\nprint('hi')\n```\nDone.", "Here: (code shown on screen). Done."),
        ("(2 + 3) * 4 = 20", "(2 + 3) times 4 = 20."),
        ("2 * 3 * 4 = 24", "2 times 3 times 4 = 24."),
        ("2^10 = 1024", "2 to the power of 10 = 1024."),
        ("15% of 240 is 36.", "15% of 240 is 36."),
        ("snake_case_name stays", "snake_case_name stays."),
        ("| a | b |\n|---|---|\n| 1 | 2 |", "a, b. 1, 2."),
        ("", ""),
        ("   \n  ", ""),
    ],
)
def test_speakable_text(reply: str, spoken: str) -> None:
    assert speakable_text(reply) == spoken


def test_long_replies_are_cut_at_a_sentence() -> None:
    reply = " ".join(f"Sentence number {index} is here." for index in range(100))
    spoken = speakable_text(reply)
    assert spoken.endswith(f"is here. {ON_SCREEN_NOTE}")
    assert len(spoken) <= tts_module.MAX_SPOKEN_CHARS + len(ON_SCREEN_NOTE) + 1


def test_long_replies_without_sentences_are_cut_at_a_word() -> None:
    spoken = speakable_text("word " * 400)
    assert spoken.endswith(f"word... {ON_SCREEN_NOTE}")


def test_mock_tts_records_and_can_fail() -> None:
    speech = MockTTS(voices=["Robot"])
    speech.speak("hello")
    assert speech.spoken == ["hello"]
    assert speech.voices() == ["Robot"]
    assert speech.describe() == "mock"
    with pytest.raises(VoiceError, match="no speaker"):
        MockTTS(error=VoiceError("no speaker")).speak("hi")
