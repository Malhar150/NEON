"""Speech-to-text: the interface and the offline faster-whisper implementation."""

from __future__ import annotations

import logging
import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from neon.config import DEFAULT_STT_LANGUAGE, DEFAULT_STT_MODEL
from neon.voice.errors import VoiceError, require

log = logging.getLogger(__name__)

WHISPER_SAMPLE_RATE = 16000
MIN_AUDIO_SECONDS = 0.1
# Approximate download sizes, shown before the first download.
MODEL_SIZES = {
    "tiny.en": "75 MB",
    "tiny": "75 MB",
    "base.en": "145 MB",
    "base": "145 MB",
    "small.en": "485 MB",
    "small": "485 MB",
    "distil-small.en": "335 MB",
    "medium.en": "1.5 GB",
    "medium": "1.5 GB",
    "distil-medium.en": "790 MB",
    "turbo": "1.6 GB",
    "large-v3-turbo": "1.6 GB",
}
# Whisper's way of saying "no words here", e.g. "[BLANK_AUDIO]" or "(silence)".
_NON_SPEECH_RE = re.compile(r"^\s*[\[(][^\])]*[\])]\s*$")
_WORD_RE = re.compile(r"\w")

Notify = Callable[[str], None]


class SpeechToText(ABC):
    """Base class for speech recognizers."""

    name: str = "stt"
    model: str = ""

    def load(self, notify: Notify | None = None) -> None:
        """Get ready to transcribe (for example load or download the model).

        ``notify`` receives progress messages for the user. Raises
        :class:`~neon.voice.errors.VoiceError` with a readable message.
        """

    @abstractmethod
    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        """Turn 16-bit mono PCM audio into text ("" when no words were recognized)."""

    def describe(self) -> str:
        return f"{self.name} ({self.model})" if self.model else self.name


class FasterWhisperSTT(SpeechToText):
    """Offline speech recognition with faster-whisper (Whisper models on the CPU).

    The model is downloaded from Hugging Face the first time it is used and
    stored in ``models_dir``; after that, everything runs offline.
    """

    name = "faster-whisper"

    def __init__(
        self,
        model: str = DEFAULT_STT_MODEL,
        *,
        language: str = DEFAULT_STT_LANGUAGE,
        models_dir: str | os.PathLike[str] | None = None,
        beam_size: int = 5,
    ) -> None:
        self.model = model
        self.language = None if language == "auto" else language
        self.models_dir = Path(models_dir) if models_dir is not None else None
        self.beam_size = beam_size
        self._whisper: Any = None
        _quiet_hugging_face()
        self._fw = require("faster_whisper")

    @property
    def loaded(self) -> bool:
        return self._whisper is not None

    def load(self, notify: Notify | None = None) -> None:
        if self._whisper is not None:
            return
        path = self._model_path(notify)
        try:
            self._whisper = self._fw.WhisperModel(path, device="cpu", compute_type="int8")
        except ValueError as exc:
            if "compute type" not in str(exc).lower():
                raise VoiceError(self._load_failure(exc)) from exc
            # A CPU without fast int8 support: use the model's own precision.
            try:
                self._whisper = self._fw.WhisperModel(path, device="cpu", compute_type="default")
            except Exception as retry_exc:  # noqa: BLE001
                raise VoiceError(self._load_failure(retry_exc)) from retry_exc
        except Exception as exc:  # noqa: BLE001 - ctranslate2 raises RuntimeError, OSError, ...
            raise VoiceError(self._load_failure(exc)) from exc

    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        self.load()
        audio = to_whisper_audio(require("numpy"), pcm, sample_rate)
        if audio.size < WHISPER_SAMPLE_RATE * MIN_AUDIO_SECONDS:
            return ""
        try:
            segments, _info = self._whisper.transcribe(
                audio,
                language=self.language,
                beam_size=self.beam_size,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            # Transcription happens lazily while the segments are read.
            text = " ".join(segment.text.strip() for segment in segments)
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"Speech recognition failed: {exc}") from exc
        return clean_transcript(text)

    def _model_path(self, notify: Notify | None) -> str:
        """A local folder with the model, downloading it the first time."""
        if os.path.isdir(self.model):
            return self.model
        is_repo_id = "/" in self.model or "\\" in self.model
        if not is_repo_id and self.model not in self._fw.available_models():
            raise VoiceError(
                f"Unknown speech model {self.model!r} (NEON_STT_MODEL). Use one of: "
                + ", ".join(self._fw.available_models())
            )
        cache = str(self.models_dir) if self.models_dir is not None else None
        try:
            return str(self._fw.download_model(self.model, local_files_only=True, cache_dir=cache))
        except Exception:  # noqa: BLE001 - not downloaded yet (the error type varies by version)
            log.debug("Speech model %s is not downloaded yet", self.model, exc_info=True)
        if notify is not None:
            size = MODEL_SIZES.get(self.model)
            about = f" (about {size})" if size else ""
            notify(f"Downloading the speech model {self.model}{about}. This happens only once...")
        try:
            return str(self._fw.download_model(self.model, cache_dir=cache))
        except Exception as exc:  # noqa: BLE001 - network and Hub errors vary
            raise VoiceError(
                f"Could not download the speech model {self.model} ({_first_line(exc)}). "
                "The first start needs an internet connection; after that, voice works offline. "
                "Check your connection and try again."
            ) from exc

    def _load_failure(self, exc: BaseException) -> str:
        return (
            f"Could not load the speech model {self.model} ({_first_line(exc)}). Try a smaller "
            "model with NEON_STT_MODEL=tiny.en in .env, or delete the models folder in Neon's "
            "data folder so it is downloaded again."
        )


def to_whisper_audio(np: Any, pcm: bytes, sample_rate: int) -> Any:
    """16-bit PCM bytes to the float32, 16 kHz array Whisper expects."""
    count = len(pcm) // 2
    audio = np.frombuffer(pcm[: count * 2], dtype="<i2").astype(np.float32) / 32768.0
    if sample_rate == WHISPER_SAMPLE_RATE or audio.size == 0:
        return audio
    if sample_rate % WHISPER_SAMPLE_RATE == 0:
        # 32 or 48 kHz: average each group of samples (a simple anti-aliasing filter).
        factor = sample_rate // WHISPER_SAMPLE_RATE
        usable = audio.size - audio.size % factor
        return audio[:usable].reshape(-1, factor).mean(axis=1).astype(np.float32)
    duration = audio.size / sample_rate
    target = np.arange(int(duration * WHISPER_SAMPLE_RATE)) / WHISPER_SAMPLE_RATE
    source = np.arange(audio.size) / sample_rate
    return np.interp(target, source, audio).astype(np.float32)


def clean_transcript(text: str) -> str:
    """Tidy recognized text; returns "" when it contains no actual words."""
    cleaned = " ".join(text.split())
    if not cleaned or _NON_SPEECH_RE.match(cleaned) or not _WORD_RE.search(cleaned):
        return ""
    return cleaned


def _quiet_hugging_face() -> None:
    # Windows without Developer Mode cannot create symlinks; the Hub then copies
    # files instead, which works fine, but would print a long warning.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    first = text[0].strip() if text else type(exc).__name__
    return first[:300]

