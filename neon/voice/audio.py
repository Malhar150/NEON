"""Microphone streams and push-to-talk recording with silence detection.

This module is pure Python so that it works (and can be tested with fake
audio) without the optional voice packages. Audio is 16-bit signed mono PCM in
native byte order, delivered as a stream of small blocks (``bytes``).

:func:`listen` records one spoken request: it waits for speech to start, then
stops after :attr:`ListenSettings.silence_seconds` of silence, or at the hard
limit :attr:`ListenSettings.max_seconds`.
"""

from __future__ import annotations

import array
import math
import operator
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable, Iterator

from neon.config import VoiceSettings

SAMPLE_WIDTH = 2  # bytes per sample (16-bit PCM)
FULL_SCALE = 32768.0

# Why a recording ended.
STOP_SILENCE = "silence"  # the speaker paused long enough
STOP_MAX_LENGTH = "max_length"  # hit the hard limit
STOP_NO_SPEECH = "no_speech"  # nobody started talking
STOP_END_OF_STREAM = "end_of_stream"  # the audio source ran out
STOP_FIXED_LENGTH = "fixed_length"  # record() reached the requested length


@dataclass(frozen=True)
class ListenSettings:
    """How :func:`listen` decides when a spoken request starts and ends."""

    #: Seconds of silence after speech that end the recording.
    silence_seconds: float = 1.0
    #: Hard limit for the whole recording, in seconds.
    max_seconds: float = 15.0
    #: Block level (RMS, 0 to 1) at or above which a block counts as speech.
    threshold: float = 0.01
    #: Give up when nobody starts talking within this many seconds.
    no_speech_seconds: float = 5.0
    #: Speech must last this long to count, so a click or a bump is ignored.
    min_speech_seconds: float = 0.1
    #: Audio kept from just before speech started, so the first word is not cut.
    preroll_seconds: float = 0.3

    @classmethod
    def from_voice_settings(cls, voice: VoiceSettings) -> ListenSettings:
        return cls(
            silence_seconds=voice.silence_seconds,
            max_seconds=voice.max_listen_seconds,
            threshold=voice.speech_threshold,
        )


@dataclass(frozen=True)
class Recording:
    """Audio captured by :func:`listen` or :func:`record`."""

    pcm: bytes
    sample_rate: int
    #: True when speech (sound above the threshold) was detected.
    heard_speech: bool
    #: Why recording stopped: one of the ``STOP_*`` constants.
    stop_reason: str
    #: The loudest block level seen (0 means the microphone sent pure silence).
    peak_level: float = 0.0
    #: A typical level of the quiet parts (the 10th percentile of block levels).
    background_level: float = 0.0

    @property
    def duration(self) -> float:
        """Length of :attr:`pcm` in seconds."""
        if self.sample_rate <= 0:
            return 0.0
        return len(self.pcm) // SAMPLE_WIDTH / self.sample_rate


class AudioStream(ABC):
    """An open microphone: iterate over it to get blocks of PCM audio.

    Iteration ends only if the source runs out (fake audio); a real microphone
    keeps producing blocks until :meth:`close` is called.
    """

    sample_rate: int = 16000

    @abstractmethod
    def __iter__(self) -> Iterator[bytes]:
        """Yield blocks of 16-bit mono PCM audio."""

    def close(self) -> None:
        """Stop recording and release the device."""

    def __enter__(self) -> AudioStream:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class Microphone(ABC):
    """A source of audio streams (a real microphone, or fake audio in tests)."""

    name: str = "microphone"

    @abstractmethod
    def open(self) -> AudioStream:
        """Start recording. Raises :class:`~neon.voice.errors.VoiceError` on failure."""

    def describe(self) -> str:
        return self.name


def level(block: bytes) -> float:
    """The loudness of a block of 16-bit PCM: its RMS, from 0 (silence) to 1."""
    count = len(block) // SAMPLE_WIDTH
    if count == 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(block[: count * SAMPLE_WIDTH])
    if sys.byteorder == "big":  # pragma: no cover - audio is little-endian everywhere Neon runs
        samples.byteswap()
    total = sum(map(operator.mul, samples, samples))
    return math.sqrt(total / count) / FULL_SCALE


def listen(stream: Iterable[bytes], sample_rate: int, settings: ListenSettings) -> Recording:
    """Record one spoken request from ``stream`` (push-to-talk).

    Waits up to ``no_speech_seconds`` for speech to start. Once speech has
    lasted ``min_speech_seconds``, recording continues until there has been
    ``silence_seconds`` of silence, or until ``max_seconds`` in total.
    """
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    no_speech_limit = min(settings.no_speech_seconds, settings.max_seconds)
    blocks: list[bytes] = []
    durations: list[float] = []
    levels: list[float] = []
    elapsed = 0.0
    loud_time = 0.0  # length of the current run of loud blocks
    quiet_time = 0.0  # silence since speech was last heard
    speech_start: int | None = None
    reason = STOP_END_OF_STREAM

    for block in stream:
        if len(block) < SAMPLE_WIDTH:
            continue
        duration = len(block) // SAMPLE_WIDTH / sample_rate
        block_level = level(block)
        blocks.append(block)
        durations.append(duration)
        levels.append(block_level)
        elapsed += duration

        if block_level >= settings.threshold:
            loud_time += duration
            quiet_time = 0.0
            if speech_start is None and loud_time >= settings.min_speech_seconds - 1e-9:
                speech_start = _onset_index(durations, loud_time, settings.preroll_seconds)
        else:
            loud_time = 0.0
            if speech_start is not None:
                quiet_time += duration

        if speech_start is not None and quiet_time >= settings.silence_seconds - 1e-9:
            reason = STOP_SILENCE
            break
        if elapsed >= settings.max_seconds - 1e-9:
            reason = STOP_MAX_LENGTH
            break
        if speech_start is None and elapsed >= no_speech_limit - 1e-9:
            reason = STOP_NO_SPEECH
            break

    keep = blocks[speech_start:] if speech_start is not None else blocks
    return Recording(
        pcm=b"".join(keep),
        sample_rate=sample_rate,
        heard_speech=speech_start is not None,
        stop_reason=reason,
        peak_level=max(levels, default=0.0),
        background_level=_percentile(levels, 0.1),
    )


def record(stream: Iterable[bytes], sample_rate: int, seconds: float) -> Recording:
    """Record a fixed length of audio (used by the voice check)."""
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    blocks: list[bytes] = []
    levels: list[float] = []
    elapsed = 0.0
    reason = STOP_END_OF_STREAM
    for block in stream:
        if len(block) < SAMPLE_WIDTH:
            continue
        blocks.append(block)
        levels.append(level(block))
        elapsed += len(block) // SAMPLE_WIDTH / sample_rate
        if elapsed >= seconds - 1e-9:
            reason = STOP_FIXED_LENGTH
            break
    return Recording(
        pcm=b"".join(blocks),
        sample_rate=sample_rate,
        heard_speech=False,
        stop_reason=reason,
        peak_level=max(levels, default=0.0),
        background_level=_percentile(levels, 0.1),
    )


def _onset_index(durations: list[float], loud_time: float, preroll: float) -> int:
    """Index of the first block to keep: where the loud run began, minus the preroll."""
    index = len(durations)
    covered = 0.0
    while index > 0 and covered < loud_time + preroll - 1e-9:
        index -= 1
        covered += durations[index]
    return index


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]
