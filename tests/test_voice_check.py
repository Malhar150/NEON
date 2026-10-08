"""``--voice-check`` with fake parts: what it prints for each kind of problem."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from neon.config import Settings, VoiceSettings
from neon.llm import OllamaProvider
from neon.voice import check
from neon.voice.errors import MISSING_EXTRA_MESSAGE, VoiceDependencyError, VoiceError
from neon.voice.microphone import MicrophoneInfo
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, Take, noise, silence, tone
from neon.voice.stt import SpeechToText
from neon.voice.tts import SilentSpeech, TextToSpeech

GOOD_RECORDING = noise(0.6) + tone(1.5, level=0.12) + noise(1.5)
MICS = [
    MicrophoneInfo(1, "Microphone Array (Realtek(R) Au", "MME", True),
    MicrophoneInfo(2, "Headset Microphone (Jabra Evol", "MME", False),
]


@dataclass
class Parts:
    """The fakes the check uses instead of real packages and hardware."""

    packages: list[str] | BaseException = field(
        default_factory=lambda: ["faster-whisper 1.2.1", "sounddevice 0.5.6", "numpy 2.4.6"]
    )
    microphones: list[MicrophoneInfo] | BaseException = field(default_factory=lambda: list(MICS))
    recording: Take = GOOD_RECORDING
    stt: SpeechToText = field(default_factory=lambda: MockSTT(["Testing one, two, three."]))
    tts: TextToSpeech = field(default_factory=lambda: MockTTS(voices=["Microsoft David Desktop", "Microsoft Zira Desktop"]))
    microphone_devices: list[Any] = field(default_factory=list)
    stt_options: list[dict[str, Any]] = field(default_factory=list)
    #: The models Ollama has downloaded, or an error for "Ollama is not running".
    ollama_models: list[str] | BaseException = field(default_factory=lambda: ["qwen3:4b", "llama3.2:latest"])


def _result(value: Any) -> Any:
    if isinstance(value, BaseException):
        raise value
    return value


@pytest.fixture
def parts(monkeypatch: pytest.MonkeyPatch) -> Parts:
    found = Parts()

    def make_microphone(device: Any) -> FakeMicrophone:
        found.microphone_devices.append(device)
        return FakeMicrophone([found.recording])

    def make_stt(model: str, **options: Any) -> SpeechToText:
        found.stt_options.append({"model": model, **options})
        return found.stt

    monkeypatch.setattr(check, "voice_package_versions", lambda: _result(found.packages))
    monkeypatch.setattr(check, "list_microphones", lambda: _result(found.microphones))
    monkeypatch.setattr(check, "SoundDeviceMicrophone", make_microphone)
    monkeypatch.setattr(check, "FasterWhisperSTT", make_stt)
    monkeypatch.setattr(check, "create_tts", lambda voice: found.tts)

    def ollama(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        models = _result(found.ollama_models)
        return httpx.Response(200, json={"models": [{"name": name} for name in models]})

    def make_provider(settings: Settings) -> OllamaProvider:
        return OllamaProvider(settings.model, settings.ollama_host, transport=httpx.MockTransport(ollama))

    monkeypatch.setattr(check, "create_provider", make_provider)
    return found


def run_check(settings: Settings | None = None) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = check.run_voice_check(settings or Settings(), write=lines.append, record_seconds=3.0)
    for index, line in enumerate(lines):
        if line.startswith("FAIL"):
            assert lines[index + 1].startswith("      Fix: "), f"no fix after {line!r}"
    return code, lines


def statuses(lines: list[str]) -> list[str]:
    return [line[:4] for line in lines if line[:4] in ("PASS", "FAIL", "SKIP")]


def test_everything_passes(parts: Parts, tmp_path: Any) -> None:
    settings = Settings(data_dir=tmp_path, voice=VoiceSettings(mic_device="headset"))
    code, lines = run_check(settings)
    assert code == 0
    assert statuses(lines) == ["PASS"] * 7
    text = "\n".join(lines)
    assert lines[0] == "NEON voice check"
    assert "Settings: speech model base.en, microphone headset, speech threshold at most 0.01" in text
    assert "PASS  Voice packages: faster-whisper 1.2.1, sounddevice 0.5.6, numpy 2.4.6" in text
    assert "PASS  Microphones: 2 found" in text
    assert "      1: Microphone Array (Realtek(R) Au (default)" in text
    assert "      2: Headset Microphone (Jabra Evol" in text
    assert 'PASS  Speaker: said "NEON voice check" with mock' in text
    assert "Voices: Microsoft David Desktop, Microsoft Zira Desktop (choose one with NEON_TTS_VOICE in .env)" in text
    assert "PASS  Speech model: base.en loaded in" in text
    assert 'say "testing one two three" now...' in text
    assert "PASS  Microphone level: 3.0 s recorded (loudest 0.12, background 0.0029, speech threshold 0.0088)" in text
    assert 'PASS  Heard: "Testing one, two, three."' in text
    assert "PASS  Language model: qwen3:4b is downloaded and Ollama is running" in text
    assert lines[-1] == "All checks passed. Start voice mode with: python cli.py --voice"

    assert parts.tts.spoken == ["NEON voice check"]  # type: ignore[attr-defined]
    assert parts.microphone_devices == ["headset"]
    assert parts.stt_options == [
        {"model": "base.en", "language": "en", "models_dir": tmp_path / "models"}
    ]


def test_missing_voice_packages(parts: Parts) -> None:
    parts.packages = VoiceDependencyError(MISSING_EXTRA_MESSAGE)
    code, lines = run_check()
    assert code == 1
    assert lines[2] == "FAIL  Voice packages are not ready"
    assert lines[3] == f"      Fix: {MISSING_EXTRA_MESSAGE}"
    assert "SKIP  Microphones (needs the voice packages)" in lines
    assert "SKIP  Speech model (needs the voice packages)" in lines
    assert "SKIP  Recording (needs a microphone)" in lines
    assert statuses(lines).count("PASS") == 2  # the speaker and the model still work without the extra
    assert lines[-1] == "1 check failed. Fix the FAIL lines above, then run: python cli.py --voice-check"


def test_no_microphones(parts: Parts) -> None:
    parts.microphones = []
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Microphones: none found" in lines
    assert any("Plug in a microphone or headset" in line for line in lines)
    assert "SKIP  Recording (needs a microphone)" in lines
    assert "SKIP  Speech recognition (needs the speech model and a recording)" in lines


def test_microphone_listing_error(parts: Parts) -> None:
    parts.microphones = VoiceError("No microphone was found. Plug one in.")
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Could not list the microphones" in lines
    assert "      Fix: No microphone was found. Plug one in." in lines


def test_silent_microphone(parts: Parts) -> None:
    parts.recording = silence(3.0)
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Microphone level: 3.0 s of pure silence (all zeros)" in lines
    assert any("Let desktop apps access your microphone" in line for line in lines)
    assert "SKIP  Speech recognition (the recording was silent)" in lines


def test_a_quiet_laptop_microphone_passes(parts: Parts) -> None:
    """Below the 0.01 setting, but well above the background noise: Neon adapts to it."""
    parts.recording = noise(1.0, level=0.0008) + tone(1.5, level=0.004) + noise(1.0, level=0.0008)
    code, lines = run_check()
    assert code == 0
    assert any(
        line.startswith("PASS  Microphone level: 3.0 s recorded (loudest 0.004, background 0.00078, speech threshold 0.0023)")
        for line in lines
    )


def test_voice_too_quiet(parts: Parts) -> None:
    parts.recording = noise(1.0, level=0.0008) + tone(1.5, level=0.0016) + noise(1.0, level=0.0008)
    code, lines = run_check()
    assert code == 1
    fail = next(line for line in lines if line.startswith("FAIL"))
    assert fail.startswith("FAIL  Microphone level: your voice was too quiet (loudest 0.0016")
    fix = lines[lines.index(fail) + 1]
    assert "raise its volume" in fix
    assert "Or set NEON_SPEECH_THRESHOLD=0.0011 in .env." in fix


def test_noisy_room(parts: Parts) -> None:
    parts.recording = noise(1.0, level=0.02) + tone(1.5, level=0.2) + noise(1.0, level=0.02)
    code, lines = run_check()
    assert code == 1
    fail = next(line for line in lines if line.startswith("FAIL"))
    assert "background noise is above the speech threshold" in fail
    fix = lines[lines.index(fail) + 1]
    assert "Set NEON_SPEECH_THRESHOLD=0.063 in .env" in fix


def test_noise_as_loud_as_the_voice(parts: Parts) -> None:
    parts.recording = noise(3.0, level=0.05)
    code, lines = run_check()
    assert code == 1
    assert any("use a headset microphone" in line for line in lines)


def test_recording_failure(parts: Parts) -> None:
    parts.recording = VoiceError("Windows did not allow Neon to use the microphone.")
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Recording failed" in lines
    assert "SKIP  Speech recognition (needs the speech model and a recording)" in lines


def test_speaker_failure(parts: Parts) -> None:
    parts.tts = MockTTS(error=VoiceError("Windows could not speak (no device). Check the speaker."))
    code, lines = run_check()
    assert code == 1
    assert 'FAIL  Speaker: could not say "NEON voice check"' in lines
    assert "      Fix: Windows could not speak (no device). Check the speaker." in lines


def test_no_offline_voice(parts: Parts, monkeypatch: pytest.MonkeyPatch) -> None:
    parts.tts = SilentSpeech("no offline voice found")
    monkeypatch.setattr(check.sys, "platform", "linux")
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Speaker: no offline voice was found, so replies are only printed" in lines
    assert any("sudo apt install espeak-ng" in line for line in lines)

    monkeypatch.setattr(check.sys, "platform", "win32")
    _, lines = run_check()
    assert any("powershell.exe" in line for line in lines)


def test_speech_turned_off(parts: Parts) -> None:
    parts.tts = SilentSpeech("NEON_TTS=off")
    code, lines = run_check(Settings(voice=VoiceSettings(tts="off")))
    assert code == 0
    assert "SKIP  Speaker (speech output is turned off with NEON_TTS=off)" in lines


def test_model_cannot_be_loaded(parts: Parts) -> None:
    parts.stt = MockSTT(load_error=VoiceError("Could not download the speech model base.en (offline)."))
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Speech model base.en could not be loaded" in lines
    assert "      Fix: Could not download the speech model base.en (offline)." in lines
    assert "SKIP  Speech recognition (needs the speech model and a recording)" in lines


def test_heard_no_words(parts: Parts) -> None:
    parts.stt = MockSTT([""])
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Heard no words" in lines
    assert any("NEON_STT_MODEL=small.en" in line for line in lines)


def test_recognition_error(parts: Parts) -> None:
    parts.stt = MockSTT([VoiceError("Speech recognition failed: boom")])
    code, lines = run_check()
    assert code == 1
    assert "FAIL  Speech recognition failed" in lines


def test_several_failures_are_counted(parts: Parts) -> None:
    parts.microphones = []
    parts.tts = MockTTS(error=VoiceError("no speaker"))
    code, lines = run_check()
    assert code == 1
    assert lines[-1] == "2 checks failed. Fix the FAIL lines above, then run: python cli.py --voice-check"


@pytest.mark.parametrize(
    ("background", "loudest", "expected"),
    [(0.003, 0.12, 0.019), (0.0, 0.1, 0.0071), (0.02, 0.2, 0.063), (0.05, 0.05, None), (0.01, 0.019, None)],
)
def test_suggest_threshold(background: float, loudest: float, expected: float | None) -> None:
    assert check.suggest_threshold(background, loudest) == expected


def test_voice_package_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check, "require", lambda module: None)
    versions = {"faster-whisper": "1.2.1", "sounddevice": "0.5.6"}

    def version(name: str) -> str:
        if name not in versions:
            raise check.importlib.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(check.importlib.metadata, "version", version)
    assert check.voice_package_versions() == ["faster-whisper 1.2.1", "sounddevice 0.5.6", "numpy ?"]


# -- the language model -----------------------------------------------------------------------


def test_missing_model_says_which_ollama_pull_to_run(parts: Parts, tmp_path: Any) -> None:
    parts.ollama_models = ["llama3.2:latest"]
    code, lines = run_check(Settings(data_dir=tmp_path))
    assert code == 1
    index = lines.index("FAIL  Language model: qwen3:4b isn't downloaded yet (until then Neon uses llama3.2)")
    assert lines[index + 1] == "      Fix: Run: ollama pull qwen3:4b"


def test_missing_model_without_a_fallback(parts: Parts, tmp_path: Any) -> None:
    parts.ollama_models = []
    code, lines = run_check(Settings(data_dir=tmp_path))
    assert code == 1
    index = lines.index(
        "FAIL  Language model: The model qwen3:4b isn't downloaded yet, so Neon can't answer questions."
    )
    assert lines[index + 1] == "      Fix: To download it, run: ollama pull qwen3:4b"


def test_ollama_not_running(parts: Parts, tmp_path: Any) -> None:
    parts.ollama_models = httpx.ConnectError("refused")
    code, lines = run_check(Settings(data_dir=tmp_path))
    assert code == 1
    index = lines.index("FAIL  Language model: Can't reach Ollama at http://127.0.0.1:11434.")
    assert "open the Ollama app" in lines[index + 1]


def test_another_model_from_the_settings(parts: Parts, tmp_path: Any) -> None:
    code, lines = run_check(Settings(data_dir=tmp_path, model="llama3.2"))
    assert code == 0
    assert "PASS  Language model: llama3.2 is downloaded and Ollama is running" in lines


def test_mock_provider_skips_the_model_check(parts: Parts, tmp_path: Any) -> None:
    code, lines = run_check(Settings(data_dir=tmp_path, provider="mock"))
    assert code == 0
    assert "SKIP  Language model (NEON_PROVIDER=mock uses the offline mock provider)" in lines


def test_a_big_computer_gets_the_bigger_model_tip(parts: Parts, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from neon.llm import sizing

    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 15.6)
    code, lines = run_check(Settings(data_dir=tmp_path))
    assert code == 0
    index = lines.index("PASS  Language model: qwen3:4b is downloaded and Ollama is running")
    assert lines[index + 1] == (
        "      Tip: Your computer has 16 GB of memory, enough for a bigger model that gives better answers. "
        "To use it, run: ollama pull qwen3:8b and then put NEON_MODEL=qwen3:8b in .env."
    )


def test_a_small_computer_gets_no_tip(parts: Parts, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from neon.llm import sizing

    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 8.0)
    code, lines = run_check(Settings(data_dir=tmp_path))
    assert code == 0
    assert not any("qwen3:8b" in line for line in lines)
