"""The real microphone, wake word, speech-to-text and text-to-speech.

Each class imports its library only when it is created, so Neon's text mode
works without any of them installed. :func:`missing_voice_packages` tells the
user exactly what to install.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from typing import Callable, Protocol

import numpy as np

from neon.voice.endpoint import FRAME_SAMPLES, SAMPLE_RATE, EndpointDetector, State

log = logging.getLogger(__name__)

INSTALL_HINT = 'Install the voice extras with:  python -m pip install -e ".[voice]"'


class VoiceSetupError(RuntimeError):
    """Voice mode can't start; the message says how to fix it."""


def missing_voice_packages(tts_engine: str = "edge", wake_word: bool = True) -> list[str]:
    needed = {"sounddevice": "sounddevice", "faster_whisper": "faster-whisper"}
    if wake_word:
        needed["openwakeword"] = "openwakeword"
    if tts_engine == "edge":
        needed["edge_tts"] = "edge-tts"
        needed["miniaudio"] = "miniaudio"
    elif tts_engine == "pyttsx3":
        needed["pyttsx3"] = "pyttsx3"
    return [pip for module, pip in needed.items() if importlib.util.find_spec(module) is None]


def _sounddevice():
    try:
        import sounddevice
    except ImportError as exc:  # also raised when PortAudio itself is missing
        raise VoiceSetupError(f"The microphone library is not available ({exc}). {INSTALL_HINT}") from exc
    return sounddevice


# -- interfaces (so the assistant can be tested with fakes) ---------------------


class Waiter(Protocol):
    def wait(self) -> bool:
        """Block until the user wants to talk. False means quit."""


class Recorder(Protocol):
    def record(self, start_timeout: float = 6.0) -> np.ndarray:
        """Record one utterance as 16 kHz int16 audio (empty if nobody spoke)."""


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray) -> str: ...


class Speaker(Protocol):
    def speak(self, text: str) -> None: ...


# -- microphone -----------------------------------------------------------------


class Microphone:
    """Records one utterance at a time, stopping after a short silence."""

    def __init__(self, min_threshold: float = 400.0, device: int | str | None = None) -> None:
        self.sd = _sounddevice()
        self.min_threshold = min_threshold
        self.device = device

    def record(self, start_timeout: float = 6.0) -> np.ndarray:
        detector = EndpointDetector(min_threshold=self.min_threshold, start_timeout=start_timeout)
        with self.sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16",
            blocksize=FRAME_SAMPLES, device=self.device,
        ) as stream:
            while detector.state in (State.WAITING, State.SPEAKING):
                frame, _overflow = stream.read(FRAME_SAMPLES)
                detector.feed(frame[:, 0].copy())
        return detector.audio()


# -- waiting for the user -----------------------------------------------------


class PushToTalk:
    """Press Enter to talk; type q to quit."""

    def __init__(self, read: Callable[[str], str] = input) -> None:
        self.read = read

    def wait(self) -> bool:
        try:
            answer = self.read("\n[Press Enter and speak, or type q to quit] ")
        except (EOFError, KeyboardInterrupt):
            return False
        return answer.strip().lower() not in ("q", "quit", "exit")


class WakeWord:
    """Listens all the time (locally, nothing is sent anywhere) for the wake word."""

    def __init__(self, name: str = "hey_jarvis", threshold: float = 0.5, device: int | str | None = None) -> None:
        self.sd = _sounddevice()
        self.name = name
        self.threshold = threshold
        self.device = device
        self.model = self._load_model(name)

    @staticmethod
    def _load_model(name: str):
        try:
            import openwakeword
            from openwakeword.model import Model
        except ImportError as exc:
            raise VoiceSetupError(f"openWakeWord is not installed ({exc}). {INSTALL_HINT}") from exc
        download = getattr(getattr(openwakeword, "utils", None), "download_models", None)
        if callable(download):  # openWakeWord 0.5+: fetch the model files once
            try:
                download(model_names=[name])
            except Exception as exc:  # noqa: BLE001 - maybe offline but already downloaded
                log.debug("Wake-word model download failed: %s", exc)
        try:
            return Model(wakeword_models=[name], inference_framework="onnx")
        except TypeError:
            # openWakeWord 0.4 takes file paths instead of names.
            paths = [p for p in openwakeword.get_pretrained_model_paths() if name in p]
            if not paths:
                raise VoiceSetupError(f"No wake-word model called '{name}' was found.") from None
            return Model(wakeword_model_paths=paths)
        except Exception as exc:  # noqa: BLE001
            raise VoiceSetupError(f"Could not load the wake word '{name}': {exc}") from exc

    def wait(self) -> bool:
        reset = getattr(self.model, "reset", None)
        if callable(reset):
            reset()  # forget scores from the last detection
        try:
            with self.sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                blocksize=FRAME_SAMPLES, device=self.device,
            ) as stream:
                while True:
                    frame, _overflow = stream.read(FRAME_SAMPLES)
                    scores = self.model.predict(frame[:, 0])
                    if scores and max(scores.values()) >= self.threshold:
                        return True
        except KeyboardInterrupt:
            return False


# -- speech to text -------------------------------------------------------------


class WhisperTranscriber:
    """Local speech recognition with faster-whisper (runs on the CPU)."""

    def __init__(self, model: str = "base.en", language: str = "en") -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise VoiceSetupError(f"faster-whisper is not installed ({exc}). {INSTALL_HINT}") from exc
        # The first start downloads the model (base.en is about 150 MB).
        self.model = WhisperModel(model, device="cpu", compute_type="int8")
        if model.endswith(".en"):
            self.language: str | None = "en"  # English-only model
        else:
            self.language = None if language == "auto" else language

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size < SAMPLE_RATE // 4:  # under a quarter second: nothing to hear
            return ""
        samples = audio.astype(np.float32) / 32768.0
        segments, _info = self.model.transcribe(
            samples, language=self.language, beam_size=1, vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()


# -- text to speech -------------------------------------------------------------


class SilentSpeaker:
    def speak(self, text: str) -> None:
        return None


class EdgeSpeaker:
    """Natural Microsoft voices via edge-tts (needs internet), played with sounddevice."""

    def __init__(self, voice: str = "en-GB-RyanNeural") -> None:
        try:
            import edge_tts
            import miniaudio
        except ImportError as exc:
            raise VoiceSetupError(f"edge-tts or miniaudio is not installed ({exc}). {INSTALL_HINT}") from exc
        self.edge_tts = edge_tts
        self.miniaudio = miniaudio
        self.sd = _sounddevice()
        self.voice = voice

    def speak(self, text: str) -> None:
        if not text.strip():
            return
        mp3 = asyncio.run(self._synthesize(text))
        if not mp3:
            return
        decoded = self.miniaudio.decode(
            mp3, output_format=self.miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=24_000
        )
        samples = np.frombuffer(decoded.samples, dtype=np.int16)
        self.sd.play(samples, decoded.sample_rate)
        self.sd.wait()

    async def _synthesize(self, text: str) -> bytes:
        chunks: list[bytes] = []
        async for chunk in self.edge_tts.Communicate(text, self.voice).stream():
            if chunk.get("type") == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)


class Pyttsx3Speaker:
    """Offline Windows voices (SAPI5). Robotic, but needs no internet."""

    def __init__(self) -> None:
        try:
            import pyttsx3
        except ImportError as exc:
            raise VoiceSetupError(f"pyttsx3 is not installed ({exc}). {INSTALL_HINT}") from exc
        self.engine = pyttsx3.init()
        self.engine.setProperty("rate", 185)

    def speak(self, text: str) -> None:
        if text.strip():
            self.engine.say(text)
            self.engine.runAndWait()


class FallbackSpeaker:
    """Use the main voice; if it fails (for example offline), use the backup."""

    def __init__(self, main: Speaker, backup: Speaker) -> None:
        self.main = main
        self.backup = backup

    def speak(self, text: str) -> None:
        try:
            self.main.speak(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("Main voice failed (%s); using the backup voice.", exc)
            self.backup.speak(text)


def make_speaker(engine: str, voice: str) -> Speaker:
    if engine == "none":
        return SilentSpeaker()
    if engine == "pyttsx3":
        return Pyttsx3Speaker()
    main = EdgeSpeaker(voice)
    try:
        backup: Speaker = Pyttsx3Speaker()
    except Exception:  # noqa: BLE001 - backup is optional
        backup = SilentSpeaker()
    return FallbackSpeaker(main, backup)
