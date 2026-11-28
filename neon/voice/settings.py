"""Voice-mode settings, read from the same ``.env`` file as the rest of Neon."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

from neon.config import ConfigError

TTS_ENGINES = ("edge", "pyttsx3", "none")


@dataclass(frozen=True)
class VoiceSettings:
    #: faster-whisper model: tiny.en, base.en (default), small.en, small, medium ...
    stt_model: str = "base.en"
    #: Language spoken to Neon ("en"), or "auto" to detect it.
    stt_language: str = "en"
    #: "edge" (natural online voices), "pyttsx3" (offline Windows voices) or "none".
    tts_engine: str = "edge"
    #: An edge-tts voice, e.g. en-GB-RyanNeural (British, Jarvis-like) or en-IN-PrabhatNeural.
    tts_voice: str = "en-GB-RyanNeural"
    #: openWakeWord model name. "hey_jarvis" ships with openWakeWord.
    wake_word: str = "hey_jarvis"
    wake_threshold: float = 0.5
    #: Lowest microphone loudness (RMS, 0-32767) that counts as speech.
    mic_threshold: int = 400
    #: Seconds to keep listening for a follow-up after Neon answers (0 = off).
    follow_up_seconds: float = 4.0


def load_voice_settings(
    env_file: str | os.PathLike[str] | None = ".env",
    *,
    environ: Mapping[str, str] | None = None,
) -> VoiceSettings:
    values: dict[str, str] = {}
    if env_file and Path(env_file).is_file():
        raw = dotenv_values(env_file, encoding="utf-8-sig")
        values = {key: value for key, value in raw.items() if value is not None}
    values.update(os.environ if environ is None else environ)

    def get(key: str, default: str) -> str:
        value = str(values.get(key) or "").strip()
        return value or default

    defaults = VoiceSettings()
    engine = get("NEON_TTS", defaults.tts_engine).lower()
    if engine not in TTS_ENGINES:
        raise ConfigError(f"NEON_TTS must be one of: {', '.join(TTS_ENGINES)} (got {engine!r})")
    return VoiceSettings(
        stt_model=get("NEON_STT_MODEL", defaults.stt_model),
        stt_language=get("NEON_STT_LANGUAGE", defaults.stt_language).lower(),
        tts_engine=engine,
        tts_voice=get("NEON_TTS_VOICE", defaults.tts_voice),
        wake_word=get("NEON_WAKE_WORD", defaults.wake_word),
        wake_threshold=_number("NEON_WAKE_THRESHOLD", get("NEON_WAKE_THRESHOLD", ""), defaults.wake_threshold, 0.05, 0.99),
        mic_threshold=int(_number("NEON_MIC_THRESHOLD", get("NEON_MIC_THRESHOLD", ""), defaults.mic_threshold, 50, 20000)),
        follow_up_seconds=_number("NEON_FOLLOW_UP_SECONDS", get("NEON_FOLLOW_UP_SECONDS", ""), defaults.follow_up_seconds, 0, 30),
    )


def _number(key: str, value: str, default: float, low: float, high: float) -> float:
    if not value:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number (got {value!r})") from None
    if not low <= number <= high:
        raise ConfigError(f"{key} must be between {low:g} and {high:g} (got {value})")
    return number
