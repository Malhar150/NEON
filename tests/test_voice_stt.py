"""Speech-to-text: FasterWhisperSTT against a fake faster_whisper module, and MockSTT."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neon.voice import stt as stt_module
from neon.voice.errors import MISSING_EXTRA_MESSAGE, VoiceDependencyError, VoiceError
from neon.voice.mock import MockSTT, silence, tone
from neon.voice.stt import FasterWhisperSTT, clean_transcript, to_whisper_audio


class FakeWhisperModel:
    def __init__(self, owner: FakeFasterWhisper, path: str, device: str, compute_type: str) -> None:
        self.owner = owner
        self.path, self.device, self.compute_type = path, device, compute_type
        self.calls: list[tuple[Any, dict[str, Any]]] = []

    def transcribe(self, audio: Any, **kwargs: Any) -> tuple[Any, Any]:
        self.calls.append((audio, kwargs))
        if self.owner.transcribe_error is not None:
            error = self.owner.transcribe_error

            def failing() -> Any:
                raise error
                yield  # pragma: no cover - makes this a generator, like faster-whisper's

            return failing(), None
        return iter(SimpleNamespace(text=text) for text in self.owner.segments), SimpleNamespace(language="en")


class FakeFasterWhisper:
    """The parts of faster_whisper that Neon uses."""

    def __init__(self) -> None:
        self.cached = True
        self.download_error: BaseException | None = None
        self.model_error: BaseException | None = None
        self.int8_supported = True
        self.transcribe_error: BaseException | None = None
        self.segments = [" Hello there.", " What time is it?"]
        self.downloads: list[tuple[str, bool, str | None]] = []
        self.models: list[FakeWhisperModel] = []

    def available_models(self) -> list[str]:
        return ["tiny.en", "base.en", "small.en", "small"]

    def download_model(self, name: str, local_files_only: bool = False, cache_dir: str | None = None) -> str:
        self.downloads.append((name, local_files_only, cache_dir))
        if local_files_only and not self.cached:
            raise FileNotFoundError("Cannot find an appropriate cached snapshot folder")
        if not local_files_only and self.download_error is not None:
            raise self.download_error
        return f"/cache/{name}"

    def WhisperModel(self, path: str, device: str = "auto", compute_type: str = "default") -> FakeWhisperModel:  # noqa: N802
        if compute_type == "int8" and not self.int8_supported:
            raise ValueError("Requested int8 compute type, but the target device or backend do not support it.")
        if self.model_error is not None:
            raise self.model_error
        model = FakeWhisperModel(self, path, device, compute_type)
        self.models.append(model)
        return model


@pytest.fixture
def fw(monkeypatch: pytest.MonkeyPatch) -> FakeFasterWhisper:
    fake = FakeFasterWhisper()
    real_require = stt_module.require
    monkeypatch.setattr(stt_module, "require", lambda name: fake if name == "faster_whisper" else real_require(name))
    # FasterWhisperSTT sets these with setdefault; pre-set them so the test leaves os.environ as it was.
    monkeypatch.setenv("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "1")
    return fake


def test_loads_a_downloaded_model_without_network(fw: FakeFasterWhisper, tmp_path: Path) -> None:
    notes: list[str] = []
    stt = FasterWhisperSTT("base.en", models_dir=tmp_path / "models")
    assert not stt.loaded
    stt.load(notify=notes.append)
    assert stt.loaded
    assert notes == []
    assert fw.downloads == [("base.en", True, str(tmp_path / "models"))]
    model = fw.models[0]
    assert (model.path, model.device, model.compute_type) == ("/cache/base.en", "cpu", "int8")
    stt.load()
    assert len(fw.models) == 1  # loaded once
    assert stt.describe() == "faster-whisper (base.en)"


def test_first_run_downloads_the_model_and_says_so(fw: FakeFasterWhisper) -> None:
    fw.cached = False
    notes: list[str] = []
    FasterWhisperSTT("base.en").load(notify=notes.append)
    assert notes == ["Downloading the speech model (first time only, about 145 MB)..."]
    assert [local for _, local, _ in fw.downloads] == [True, False]


def test_download_message_without_a_known_size(fw: FakeFasterWhisper) -> None:
    fw.cached = False
    notes: list[str] = []
    FasterWhisperSTT("Systran/faster-whisper-small").load(notify=notes.append)
    assert notes == ["Downloading the speech model (first time only)..."]


def test_download_progress_is_reported(fw: FakeFasterWhisper, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The window shows how far the 145 MB first download has got."""
    monkeypatch.setattr(stt_module, "PROGRESS_SECONDS", 0.02)
    models = tmp_path / "models"
    models.mkdir()
    (models / "other-model.bin").write_bytes(b"x" * 1000)  # already there: not counted
    fw.cached = False
    real_download = fw.download_model

    def slow_download(name: str, local_files_only: bool = False, cache_dir: str | None = None) -> str:
        if not local_files_only:
            blobs = models / "models--Systran--faster-whisper-base.en" / "blobs"
            blobs.mkdir(parents=True)
            for part in range(5):
                (blobs / f"part{part}.incomplete").write_bytes(b"y" * 4000)
                time.sleep(0.03)
        return real_download(name, local_files_only, cache_dir)

    monkeypatch.setattr(fw, "download_model", slow_download)
    seen: list[tuple[int, float]] = []
    stt = FasterWhisperSTT("base.en", models_dir=models)
    stt.on_progress = lambda done, seconds: seen.append((done, seconds))
    stt.load()
    assert stt.loaded
    assert seen, "no progress was reported"
    assert all(0 <= done <= 20000 for done, _ in seen)
    assert seen[-1][0] >= 8000
    assert [seconds for _, seconds in seen] == sorted(seconds for _, seconds in seen)


def test_an_incomplete_model_is_downloaded_again(fw: FakeFasterWhisper, monkeypatch: pytest.MonkeyPatch) -> None:
    """A first download cut short leaves files behind that do not load: fetch the rest."""
    real_model = fw.WhisperModel
    failures = [RuntimeError("Unable to open file 'model.bin' in model '/cache/base.en'")]

    def model(path: str, device: str = "auto", compute_type: str = "default") -> FakeWhisperModel:
        if failures:
            raise failures.pop()
        return real_model(path, device, compute_type)

    monkeypatch.setattr(fw, "WhisperModel", model)
    notes: list[str] = []
    stt = FasterWhisperSTT("base.en")
    stt.load(notify=notes.append)
    assert stt.loaded
    assert notes == [stt_module.DOWNLOADING_AGAIN]
    assert [local for _, local, _ in fw.downloads] == [True, False]


def test_an_incomplete_model_offline_keeps_the_first_error(fw: FakeFasterWhisper) -> None:
    fw.model_error = RuntimeError("Unable to open file 'model.bin'")
    fw.download_error = ConnectionError("offline")
    with pytest.raises(VoiceError, match="Could not load the speech model base.en .Unable to open file 'model.bin'"):
        FasterWhisperSTT("base.en").load()


def test_download_failure_explains_the_internet_is_needed_once(fw: FakeFasterWhisper) -> None:
    fw.cached = False
    fw.download_error = ConnectionError("Failed to resolve 'huggingface.co'\nmore details")
    with pytest.raises(VoiceError) as info:
        FasterWhisperSTT("base.en").load()
    message = str(info.value)
    assert "Could not download the speech model base.en (Failed to resolve 'huggingface.co')" in message
    assert "needs an internet connection" in message
    assert "more details" not in message


def test_a_model_folder_is_used_directly(fw: FakeFasterWhisper, tmp_path: Path) -> None:
    folder = tmp_path / "my-model"
    folder.mkdir()
    stt = FasterWhisperSTT(str(folder))
    stt.load()
    assert fw.downloads == []
    assert fw.models[0].path == str(folder)


def test_unknown_model_name(fw: FakeFasterWhisper) -> None:
    with pytest.raises(VoiceError, match="Unknown speech model 'huge.en'.*tiny.en, base.en"):
        FasterWhisperSTT("huge.en").load()


def test_falls_back_when_int8_is_not_supported(fw: FakeFasterWhisper) -> None:
    fw.int8_supported = False
    FasterWhisperSTT("base.en").load()
    assert fw.models[0].compute_type == "default"


@pytest.mark.parametrize("error", [RuntimeError("Unable to open file 'model.bin'"), ValueError("bad config")])
def test_model_load_failure(fw: FakeFasterWhisper, error: Exception) -> None:
    fw.model_error = error
    with pytest.raises(VoiceError, match="Could not load the speech model base.en.*NEON_STT_MODEL=tiny.en"):
        FasterWhisperSTT("base.en").load()


def test_int8_fallback_failure(fw: FakeFasterWhisper) -> None:
    fw.int8_supported = False
    fw.model_error = RuntimeError("out of memory")
    with pytest.raises(VoiceError, match="out of memory"):
        FasterWhisperSTT("base.en").load()


def test_missing_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(VoiceDependencyError) as info:
        FasterWhisperSTT()
    assert str(info.value) == MISSING_EXTRA_MESSAGE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Hello   there.  ", "Hello there."),
        ("What time\nis it?", "What time is it?"),
        ("", ""),
        ("   ", ""),
        ("[BLANK_AUDIO]", ""),
        ("(silence)", ""),
        (" ... ", ""),
        ("Add a note: call mom.", "Add a note: call mom."),
        ("15% of 240", "15% of 240"),
    ],
)
def test_clean_transcript(raw: str, expected: str) -> None:
    assert clean_transcript(raw) == expected


# -- transcription (needs numpy, which comes with the voice extra) -------------


@pytest.fixture
def np() -> Any:
    return pytest.importorskip("numpy", reason='numpy comes with the voice extra: pip install -e ".[voice]"')


def test_transcribe_joins_segments(fw: FakeFasterWhisper, np: Any) -> None:
    stt = FasterWhisperSTT("base.en", language="en")
    assert stt.transcribe(tone(1.0), 16000) == "Hello there. What time is it?"
    audio, options = fw.models[0].calls[0]
    assert audio.dtype == np.float32
    assert audio.shape == (16000,)
    assert float(abs(audio).max()) == pytest.approx(0.2 * 2**0.5, abs=0.01)
    assert options["language"] == "en"
    assert options["vad_filter"] is False
    assert options["condition_on_previous_text"] is False


def test_auto_language(fw: FakeFasterWhisper, np: Any) -> None:
    stt = FasterWhisperSTT("small", language="auto")
    stt.transcribe(tone(0.5), 16000)
    assert fw.models[0].calls[0][1]["language"] is None


def test_too_short_audio_is_not_transcribed(fw: FakeFasterWhisper, np: Any) -> None:
    stt = FasterWhisperSTT()
    assert stt.transcribe(tone(0.05), 16000) == ""
    assert stt.transcribe(b"", 16000) == ""
    assert fw.models[0].calls == []


def test_non_speech_output_becomes_empty(fw: FakeFasterWhisper, np: Any) -> None:
    fw.segments = [" [BLANK_AUDIO]"]
    assert FasterWhisperSTT().transcribe(tone(1.0), 16000) == ""


def test_transcription_errors_are_wrapped(fw: FakeFasterWhisper, np: Any) -> None:
    fw.transcribe_error = RuntimeError("bad audio")
    with pytest.raises(VoiceError, match="Speech recognition failed: bad audio"):
        FasterWhisperSTT().transcribe(tone(1.0), 16000)


@pytest.mark.parametrize(("rate", "expected"), [(16000, 16000), (48000, 16000), (32000, 16000), (44100, 16000), (8000, 16000)])
def test_audio_is_resampled_to_16_khz(np: Any, rate: int, expected: int) -> None:
    audio = to_whisper_audio(np, tone(1.0, sample_rate=rate), rate)
    assert audio.dtype == np.float32
    assert abs(audio.size - expected) <= 1
    # The level survives resampling.
    assert float(np.sqrt(np.mean(audio**2))) == pytest.approx(0.2, abs=0.02)


def test_resampling_edge_cases(np: Any) -> None:
    assert to_whisper_audio(np, b"", 48000).size == 0
    assert to_whisper_audio(np, silence(0.1) + b"\x01", 16000).size == 1600


# -- MockSTT -------------------------------------------------------------------


def test_mock_stt_script_and_calls() -> None:
    stt = MockSTT(["hello", VoiceError("garbled")])
    stt.load()
    assert stt.loaded
    assert stt.transcribe(b"\x00\x00" * 10, 16000) == "hello"
    with pytest.raises(VoiceError, match="garbled"):
        stt.transcribe(b"", 48000)
    with pytest.raises(VoiceError, match="ran out"):
        stt.transcribe(b"", 16000)
    assert stt.calls == [(20, 16000), (0, 48000), (0, 16000)]
    assert stt.describe() == "mock (scripted)"


def test_mock_stt_responder_and_load_error() -> None:
    stt = MockSTT(responder=lambda pcm, rate: f"{len(pcm)} bytes at {rate}")
    assert stt.transcribe(b"1234", 8000) == "4 bytes at 8000"
    with pytest.raises(VoiceError, match="no model"):
        MockSTT(load_error=VoiceError("no model")).load()
