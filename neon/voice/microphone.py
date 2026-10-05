"""The real microphone, through the ``sounddevice`` package (PortAudio).

``sounddevice`` is part of the optional voice extra and is imported only when
a microphone is actually used.
"""

from __future__ import annotations

import logging
import queue
from dataclasses import dataclass
from typing import Any, Iterator

from neon.voice.audio import AudioStream, Microphone
from neon.voice.errors import VoiceError, require

log = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000  # what speech recognition wants
BLOCK_SECONDS = 0.03
NO_AUDIO_TIMEOUT = 3.0  # seconds without any audio before giving up
_POLL_SECONDS = 0.1  # short waits keep Ctrl+C responsive on Windows

_VOICE_CHECK_HINT = "Run: python cli.py --voice-check"
_PRIVACY_FIX = (
    "Open Windows Settings > Privacy & security > Microphone and turn on 'Microphone access' "
    "and 'Let desktop apps access your microphone'"
)


@dataclass(frozen=True)
class MicrophoneInfo:
    """One input device, as listed by :func:`list_microphones`."""

    index: int
    name: str
    host_api: str
    is_default: bool


def list_microphones(sd: Any = None) -> list[MicrophoneInfo]:
    """The microphones PortAudio can see.

    Windows lists every microphone once per audio driver (MME, DirectSound,
    WASAPI, ...); to keep the list readable only the devices of the default
    driver are shown, unless it has none.
    """
    sd = sd if sd is not None else require("sounddevice")
    try:
        devices = list(sd.query_devices())
        host_apis = list(sd.query_hostapis())
        default_api = int(sd.default.hostapi)
    except Exception as exc:  # noqa: BLE001 - PortAudio errors have no common base we can rely on
        raise microphone_error(exc) from exc
    default_input = -1
    if 0 <= default_api < len(host_apis):
        default_input = int(host_apis[default_api].get("default_input_device", -1))

    inputs = [
        (index, device)
        for index, device in enumerate(devices)
        if int(device.get("max_input_channels", 0)) > 0
    ]
    preferred = [(index, device) for index, device in inputs if device.get("hostapi") == default_api]
    found = []
    for index, device in preferred or inputs:
        api = device.get("hostapi", -1)
        api_name = host_apis[api]["name"] if 0 <= api < len(host_apis) else "?"
        found.append(
            MicrophoneInfo(
                index=index,
                name=str(device.get("name", "?")),
                host_api=str(api_name),
                is_default=index == default_input,
            )
        )
    return found


def describe_microphones(found: list[MicrophoneInfo], *, skip: int | None = None) -> str:
    """``1: Microphone Array (default), 2: Headset Microphone`` for messages."""
    return ", ".join(
        f"{mic.index}: {mic.name}{' (default)' if mic.is_default else ''}" for mic in found if mic.index != skip
    )


def _choices(sd: Any) -> str:
    """The microphones to choose from, for an error message (never raises)."""
    try:
        found = list_microphones(sd)
    except Exception:  # noqa: BLE001 - the message is still useful without the list
        log.debug("Could not list the microphones", exc_info=True)
        return ""
    if not found:
        return " No microphones were found at all."
    return f" Microphones: {describe_microphones(found)}."


def find_microphone(sd: Any, wanted: int | str | None) -> int | None:
    """Turn ``NEON_MIC_DEVICE`` into a device number (None means the system default)."""
    if wanted is None or wanted == "":
        return None
    try:
        devices = list(sd.query_devices())
        default_api = int(sd.default.hostapi)
    except Exception as exc:  # noqa: BLE001
        raise microphone_error(exc) from exc
    inputs = [
        index for index, device in enumerate(devices) if int(device.get("max_input_channels", 0)) > 0
    ]
    if isinstance(wanted, int):
        if wanted in inputs:
            return wanted
        raise VoiceError(
            f"NEON_MIC_DEVICE={wanted} is not a microphone.{_choices(sd)} Set NEON_MIC_DEVICE in "
            f".env to one of these numbers (or part of a name), or leave it blank for the default. "
            f"{_VOICE_CHECK_HINT} to test it."
        )
    needle = wanted.strip().lower()
    matches = [index for index in inputs if needle in str(devices[index].get("name", "")).lower()]
    if not matches:
        raise VoiceError(
            f"No microphone name contains {wanted!r} (NEON_MIC_DEVICE).{_choices(sd)} Set "
            "NEON_MIC_DEVICE in .env to one of these numbers (or part of a name), or leave it blank "
            f"for the default. {_VOICE_CHECK_HINT} to test it."
        )
    preferred = [index for index in matches if devices[index].get("hostapi") == default_api]
    return (preferred or matches)[0]


def microphone_error(exc: BaseException, sd: Any = None) -> VoiceError:
    """Turn a PortAudio error into a message with a fix (and, given ``sd``, the microphones)."""
    detail = str(exc).strip() or type(exc).__name__
    lowered = detail.lower()
    choices = _choices(sd) if sd is not None else ""
    if "querying device -1" in lowered or "no default input" in lowered:
        return VoiceError(
            "No microphone was found. Plug one in (or turn it on in Windows Settings > System > "
            f"Sound > Input), then restart Neon.{choices} {_VOICE_CHECK_HINT}"
        )
    if "unanticipated host error" in lowered or "-9999" in lowered:
        return VoiceError(
            f"Windows did not allow Neon to use the microphone ({detail}). {_PRIVACY_FIX}, "
            "and close other apps that may be using the microphone."
        )
    if "device unavailable" in lowered or "-9985" in lowered:
        return VoiceError(
            f"The microphone is busy or was unplugged ({detail}). Close other apps that use it "
            "or plug it back in, then try again."
        )
    if any(text in lowered for text in ("invalid device", "invalid number of channels", "-9996", "-9998")):
        return VoiceError(
            f"This microphone cannot be used ({detail}). Pick another one with NEON_MIC_DEVICE "
            f"in .env.{choices or ' ' + _VOICE_CHECK_HINT + ' to see the list.'}"
        )
    return VoiceError(f"Could not use the microphone ({detail}).{choices} {_VOICE_CHECK_HINT}")


class SoundDeviceStream(AudioStream):
    """An open PortAudio input stream delivering blocks of 16-bit mono PCM."""

    def __init__(self, sd: Any, device: int | None, block_seconds: float = BLOCK_SECONDS) -> None:
        self._stream: Any = None
        self._queue: queue.Queue[bytes] = queue.Queue()
        self._warned = False
        self.sample_rate = _pick_sample_rate(sd, device)
        log.info("Opening the microphone (device %s) at %d Hz", "default" if device is None else device, self.sample_rate)
        try:
            self._stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                blocksize=max(1, int(self.sample_rate * block_seconds)),
                device=device,
                channels=1,
                dtype="int16",
                callback=self._callback,
            )
            self._stream.start()
        except Exception as exc:  # noqa: BLE001 - PortAudioError, ValueError, ...
            self.close()
            raise microphone_error(exc, sd) from exc

    def _callback(self, indata: Any, frames: int, time_info: Any, status: Any) -> None:
        # Runs on PortAudio's thread: only hand the audio over, and never raise
        # (an error here would silently stop the recording).
        try:
            if status and not self._warned:
                self._warned = True
                log.info("Microphone status: %s", status)
            self._queue.put(bytes(indata))
        except Exception:  # noqa: BLE001
            log.error("The microphone callback failed", exc_info=True)

    def __iter__(self) -> Iterator[bytes]:
        while True:
            yield self.read()

    def read(self) -> bytes:
        """The next block of audio. Raises :class:`VoiceError` if the microphone goes quiet."""
        waited = 0.0
        while True:
            try:
                return self._queue.get(timeout=_POLL_SECONDS)
            except queue.Empty:
                waited += _POLL_SECONDS
                if waited >= NO_AUDIO_TIMEOUT:
                    raise VoiceError(
                        "The microphone stopped sending audio. Check that it is still connected, "
                        f"then try again. {_VOICE_CHECK_HINT}"
                    ) from None

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:  # noqa: BLE001 - closing must never fail
            log.debug("Could not stop the microphone stream", exc_info=True)
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            log.debug("Could not close the microphone stream", exc_info=True)


class SoundDeviceMicrophone(Microphone):
    """The system microphone (or the one chosen with ``NEON_MIC_DEVICE``)."""

    def __init__(self, device: int | str | None = None, *, block_seconds: float = BLOCK_SECONDS) -> None:
        self._sd = require("sounddevice")
        self.device = find_microphone(self._sd, device)
        self.block_seconds = block_seconds
        self.name = self._device_name()
        log.info("Microphone: %s (NEON_MIC_DEVICE=%s)", self.name, "" if device is None else device)

    def open(self) -> AudioStream:
        return SoundDeviceStream(self._sd, self.device, self.block_seconds)

    def others(self) -> str:
        found = self._list()
        current = self.device if self.device is not None else next(
            (mic.index for mic in found if mic.is_default), None
        )
        return describe_microphones(found, skip=current)

    def _list(self) -> list[MicrophoneInfo]:
        try:
            return list_microphones(self._sd)
        except Exception:  # noqa: BLE001 - only used to make a message more helpful
            log.debug("Could not list the microphones", exc_info=True)
            return []

    def _device_name(self) -> str:
        try:
            name = str(self._sd.query_devices(self.device, "input")["name"])
        except Exception:  # noqa: BLE001 - no default microphone yet; open() explains it
            return "system default"
        return f"{name} (system default)" if self.device is None else name


def _pick_sample_rate(sd: Any, device: int | None) -> int:
    """16 kHz when the device accepts it, otherwise its own rate (resampled later)."""
    try:
        sd.check_input_settings(device=device, channels=1, dtype="int16", samplerate=TARGET_SAMPLE_RATE)
        return TARGET_SAMPLE_RATE
    except Exception:  # noqa: BLE001 - fall back to the device's native rate
        pass
    try:
        rate = int(sd.query_devices(device, "input")["default_samplerate"])
    except Exception as exc:  # noqa: BLE001
        raise microphone_error(exc, sd) from exc
    return rate if rate > 0 else TARGET_SAMPLE_RATE
