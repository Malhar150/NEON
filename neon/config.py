"""Configuration loading for NEON.

Settings are resolved in this order (first match wins):

1. explicit ``overrides`` (for example command-line flags),
2. real environment variables,
3. the ``.env`` file,
4. the built-in defaults below.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping
from urllib.parse import urlsplit

from dotenv import dotenv_values

PROVIDERS = ("ollama", "mock")

DEFAULT_PROVIDER = "ollama"
DEFAULT_MODEL = "qwen3:4b"
#: Used instead of the configured model when that one is not downloaded but this one is.
FALLBACK_MODEL = "llama3.2"
# 127.0.0.1 rather than "localhost": on Windows, "localhost" may try IPv6 first,
# which adds a noticeable delay when Ollama only listens on IPv4.
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_DATA_DIR = "data"
DEFAULT_MAX_STEPS = 6
DEFAULT_TIMEOUT = 120.0
OLLAMA_DEFAULT_PORT = 11434

# Voice (see neon/voice/). The speech models are those of faster-whisper; a model
# can also be given as a Hugging Face repository id ("org/name") or a folder path.
STT_MODELS = (
    "tiny.en",
    "tiny",
    "base.en",
    "base",
    "small.en",
    "small",
    "medium.en",
    "medium",
    "large-v1",
    "large-v2",
    "large-v3",
    "large",
    "distil-small.en",
    "distil-medium.en",
    "distil-large-v2",
    "distil-large-v3",
    "distil-large-v3.5",
    "large-v3-turbo",
    "turbo",
)
TTS_MODES = ("auto", "off")
DEFAULT_STT_MODEL = "base.en"
DEFAULT_STT_LANGUAGE = "en"
DEFAULT_SILENCE_SECONDS = 1.0
DEFAULT_MAX_LISTEN_SECONDS = 15.0
DEFAULT_SPEECH_THRESHOLD = 0.01
DEFAULT_TTS = "auto"
DEFAULT_TTS_RATE = 0

_TTS_ALIASES = {
    "auto": "auto",
    "on": "auto",
    "yes": "auto",
    "true": "auto",
    "1": "auto",
    "off": "off",
    "no": "off",
    "false": "off",
    "0": "off",
    "none": "off",
}
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}$")


class ConfigError(ValueError):
    """An invalid configuration value. The message is meant for the user."""


@dataclass(frozen=True)
class VoiceSettings:
    """Settings for voice mode (``python cli.py --voice``)."""

    #: faster-whisper model name, Hugging Face repository id, or model folder.
    stt_model: str = DEFAULT_STT_MODEL
    #: Language code for speech recognition, or "auto" to detect it.
    stt_language: str = DEFAULT_STT_LANGUAGE
    #: Microphone number or part of its name; None means the system default.
    mic_device: int | str | None = None
    #: Seconds of silence after speech that end a recording.
    silence_seconds: float = DEFAULT_SILENCE_SECONDS
    #: Hard limit for one recording, in seconds.
    max_listen_seconds: float = DEFAULT_MAX_LISTEN_SECONDS
    #: The most a microphone level (RMS, 0 to 1) has to be to count as speech. Neon
    #: measures the background noise as it starts listening and uses a lower
    #: threshold when the room (or the microphone) is quiet.
    speech_threshold: float = DEFAULT_SPEECH_THRESHOLD
    #: "auto" speaks replies with the system voice; "off" only prints them.
    tts: str = DEFAULT_TTS
    #: Part of the name of the system voice to use; empty means the default voice.
    tts_voice: str = ""
    #: Speaking rate from -10 (slow) to 10 (fast); 0 is normal.
    tts_rate: int = DEFAULT_TTS_RATE


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Neon."""

    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    ollama_host: str = DEFAULT_OLLAMA_HOST
    data_dir: Path = Path(DEFAULT_DATA_DIR)
    max_steps: int = DEFAULT_MAX_STEPS
    request_timeout: float = DEFAULT_TIMEOUT
    voice: VoiceSettings = field(default_factory=VoiceSettings)
    #: The city the weather skill uses when none is named; empty means "ask which city".
    city: str = ""

    @property
    def reminders_file(self) -> Path:
        """Where reminders, timers and alarms are stored."""
        return self.data_dir / "reminders.json"

    @property
    def history_file(self) -> Path:
        """Where the conversation history is stored."""
        return self.data_dir / "history.json"

    @property
    def models_dir(self) -> Path:
        """Where downloaded speech models are stored."""
        return self.data_dir / "models"


def load_settings(
    env_file: str | os.PathLike[str] | None = ".env",
    *,
    environ: Mapping[str, str] | None = None,
    overrides: Mapping[str, str | None] | None = None,
    base_dir: str | os.PathLike[str] | None = None,
) -> Settings:
    """Build :class:`Settings` from a ``.env`` file, the environment and overrides.

    ``env_file`` may point to a file that does not exist; it is then ignored.
    ``environ`` defaults to ``os.environ``. A relative ``NEON_DATA_DIR`` is
    resolved against ``base_dir``, which defaults to the folder of ``env_file``.
    Raises :class:`ConfigError` with a readable message for invalid values.
    """
    env_path = Path(env_file) if env_file else None
    file_values: dict[str, str] = {}
    if env_path is not None and env_path.is_file():
        try:
            # utf-8-sig tolerates the byte-order mark that Windows Notepad may add.
            raw = dotenv_values(env_path, encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"could not read {env_path}: {exc}") from exc
        file_values = {key: value for key, value in raw.items() if value is not None}

    merged: dict[str, str] = dict(file_values)
    merged.update(os.environ if environ is None else environ)
    if overrides:
        merged.update({key: value for key, value in overrides.items() if value is not None})

    def get(key: str) -> str | None:
        value = merged.get(key)
        if value is None or not str(value).strip():
            return None
        return str(value).strip()

    provider = (get("NEON_PROVIDER") or DEFAULT_PROVIDER).lower()
    if provider not in PROVIDERS:
        raise ConfigError(
            f"NEON_PROVIDER must be one of: {', '.join(PROVIDERS)} (got {provider!r})"
        )

    if base_dir is not None:
        base = Path(base_dir)
    elif env_path is not None:
        base = env_path.parent
    else:
        base = Path.cwd()
    data_dir = Path(get("NEON_DATA_DIR") or DEFAULT_DATA_DIR).expanduser()
    if not data_dir.is_absolute():
        data_dir = base.resolve() / data_dir

    model = get("NEON_MODEL") or DEFAULT_MODEL
    if is_cloud_model(model):
        raise ConfigError(
            f"NEON_MODEL={model} is an online model that runs on Ollama's servers, not on your computer. "
            f"Neon only uses free models on your own computer: set NEON_MODEL={DEFAULT_MODEL} "
            f"(or {FALLBACK_MODEL})"
        )

    return Settings(
        provider=provider,
        model=model,
        ollama_host=normalize_ollama_host(get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST),
        data_dir=data_dir,
        max_steps=_parse_int("NEON_MAX_STEPS", get("NEON_MAX_STEPS"), DEFAULT_MAX_STEPS, 1, 50),
        request_timeout=_parse_float("OLLAMA_TIMEOUT", get("OLLAMA_TIMEOUT"), DEFAULT_TIMEOUT),
        voice=_voice_settings(get),
        city=" ".join((get("NEON_CITY") or "").split()),
    )


def is_cloud_model(model: str) -> bool:
    """True for Ollama's online models ("gpt-oss:120b-cloud", "qwen3-coder:cloud"), which Neon never uses."""
    return re.search(r"(?:^|[:\-])cloud$", model.strip().lower()) is not None


def _voice_settings(get: Callable[[str], str | None]) -> VoiceSettings:
    stt_model = get("NEON_STT_MODEL") or DEFAULT_STT_MODEL
    if stt_model.lower() in STT_MODELS:
        stt_model = stt_model.lower()
    elif not any(sep in stt_model for sep in "/\\"):
        raise ConfigError(
            f"NEON_STT_MODEL must be one of: {', '.join(STT_MODELS)}, or a model folder "
            f"(got {stt_model!r})"
        )
    language = (get("NEON_STT_LANGUAGE") or DEFAULT_STT_LANGUAGE).lower()
    if language != "auto" and not _LANGUAGE_RE.match(language):
        raise ConfigError(
            f"NEON_STT_LANGUAGE must be a language code such as en or hi, or auto (got {language!r})"
        )
    if stt_model.endswith(".en") and language != "en":
        multilingual = stt_model[:-3] if stt_model[:-3] in STT_MODELS else "small"
        raise ConfigError(
            f"NEON_STT_MODEL={stt_model} only understands English; set NEON_STT_LANGUAGE=en "
            f"or pick a multilingual model such as {multilingual}"
        )

    mic = get("NEON_MIC_DEVICE")
    mic_device: int | str | None = int(mic) if mic is not None and mic.isdigit() else mic

    silence = _parse_number(
        "NEON_SILENCE_SECONDS", get("NEON_SILENCE_SECONDS"), DEFAULT_SILENCE_SECONDS, 0.3, 5.0
    )
    max_listen = _parse_number(
        "NEON_MAX_LISTEN_SECONDS", get("NEON_MAX_LISTEN_SECONDS"), DEFAULT_MAX_LISTEN_SECONDS, 3.0, 120.0
    )
    if silence >= max_listen:
        raise ConfigError(
            f"NEON_SILENCE_SECONDS ({silence:g}) must be shorter than "
            f"NEON_MAX_LISTEN_SECONDS ({max_listen:g})"
        )
    threshold = _parse_number(
        "NEON_SPEECH_THRESHOLD", get("NEON_SPEECH_THRESHOLD"), DEFAULT_SPEECH_THRESHOLD, 0.0001, 0.5
    )

    raw_tts = (get("NEON_TTS") or DEFAULT_TTS).lower()
    tts = _TTS_ALIASES.get(raw_tts)
    if tts is None:
        raise ConfigError(f"NEON_TTS must be one of: {', '.join(TTS_MODES)} (got {raw_tts!r})")

    return VoiceSettings(
        stt_model=stt_model,
        stt_language=language,
        mic_device=mic_device,
        silence_seconds=silence,
        max_listen_seconds=max_listen,
        speech_threshold=threshold,
        tts=tts,
        tts_voice=get("NEON_TTS_VOICE") or "",
        tts_rate=_parse_int("NEON_TTS_RATE", get("NEON_TTS_RATE"), DEFAULT_TTS_RATE, -10, 10),
    )


def normalize_ollama_host(value: str) -> str:
    """Turn the forms people use for ``OLLAMA_HOST`` into a full base URL.

    Accepts ``http://host:port``, ``host:port``, ``host`` and ``0.0.0.0`` (the
    Ollama *server* bind address, which clients cannot always connect to).
    """
    raw = value.strip()
    if not raw:
        return DEFAULT_OLLAMA_HOST
    has_scheme = "://" in raw
    if not has_scheme:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ConfigError(f"OLLAMA_HOST is not a valid address: {value!r}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(
            f"OLLAMA_HOST must look like http://127.0.0.1:11434 (got {value!r})"
        )
    hostname = parts.hostname
    if hostname in ("0.0.0.0", "::"):
        hostname = "127.0.0.1"
    if port is None and not has_scheme:
        port = OLLAMA_DEFAULT_PORT
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        netloc += f":{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def _parse_int(key: str, value: str | None, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ConfigError(f"{key} must be a whole number (got {value!r})") from None
    if not minimum <= number <= maximum:
        raise ConfigError(f"{key} must be between {minimum} and {maximum} (got {number})")
    return number


def _parse_number(
    key: str, value: str | None, default: float, minimum: float, maximum: float
) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number (got {value!r})") from None
    if not minimum <= number <= maximum:  # also rejects nan
        raise ConfigError(f"{key} must be between {minimum:g} and {maximum:g} (got {value!r})")
    return number


def _parse_float(key: str, value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number of seconds (got {value!r})") from None
    if not number > 0 or number == float("inf"):
        raise ConfigError(f"{key} must be greater than 0 (got {value!r})")
    return number
