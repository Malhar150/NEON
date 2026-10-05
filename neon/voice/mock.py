"""Offline stand-ins for the microphone, speech recognition and speech output.

They need no audio hardware and none of the optional voice packages, so the
tests (and anyone without a microphone) can run the whole voice loop:

* :class:`FakeMicrophone` replays prepared audio, built with :func:`tone`,
  :func:`silence` and :func:`noise`.
* :class:`MockSTT` returns scripted transcripts and records what it was given.
* :class:`MockTTS` records what it was asked to say.
"""

from __future__ import annotations

import array
import math
import random
import sys
from collections import deque
from typing import Callable, Iterable, Iterator, Union

from neon.voice.audio import AudioStream, Microphone
from neon.voice.errors import VoiceError
from neon.voice.stt import Notify, SpeechToText
from neon.voice.tts import TextToSpeech

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_BLOCK_SECONDS = 0.03


def tone(
    seconds: float,
    *,
    level: float = 0.2,
    frequency: float = 220.0,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> bytes:
    """A sine wave whose RMS level is ``level`` (0 to 1): stands in for speech."""
    amplitude = min(1.0, level * math.sqrt(2)) * 32767
    count = int(round(seconds * sample_rate))
    step = 2 * math.pi * frequency / sample_rate
    return _pcm(int(amplitude * math.sin(step * index)) for index in range(count))


def silence(seconds: float, *, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
    """Digital silence (all zeros)."""
    return bytes(2 * int(round(seconds * sample_rate)))


def noise(
    seconds: float,
    *,
    level: float = 0.003,
    seed: int = 0,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> bytes:
    """Quiet random background noise with an RMS level of about ``level``."""
    rng = random.Random(seed)
    spread = level * math.sqrt(3) * 32767  # uniform noise: RMS = spread / sqrt(3)
    count = int(round(seconds * sample_rate))
    return _pcm(int(rng.uniform(-spread, spread)) for _ in range(count))


def _pcm(samples: Iterable[int]) -> bytes:
    data = array.array("h", (max(-32768, min(32767, sample)) for sample in samples))
    if sys.byteorder == "big":  # pragma: no cover
        data.byteswap()
    return data.tobytes()


class FakeAudioStream(AudioStream):
    """Replays one recording in blocks, then ends (or raises ``error`` at the end)."""

    def __init__(
        self,
        pcm: bytes,
        *,
        sample_rate: int,
        block_seconds: float,
        error: BaseException | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.block_bytes = max(2, int(sample_rate * block_seconds) * 2)
        self.pcm = pcm
        self.error = error
        self.blocks_read = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for start in range(0, len(self.pcm), self.block_bytes):
            if self.closed:
                return
            self.blocks_read += 1
            yield self.pcm[start : start + self.block_bytes]
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed = True


Take = Union[bytes, FakeAudioStream, BaseException]


class FakeMicrophone(Microphone):
    """A microphone that plays back prepared audio, one recording per :meth:`open`.

    Each item of ``recordings`` is the PCM audio for one listen, a prepared
    :class:`FakeAudioStream`, or an exception to raise when the microphone is
    opened. When they run out, the microphone delivers silence.
    """

    name = "fake microphone"

    def __init__(
        self,
        recordings: Iterable[Take] = (),
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        block_seconds: float = DEFAULT_BLOCK_SECONDS,
        others: str = "",
    ) -> None:
        self.sample_rate = sample_rate
        self.block_seconds = block_seconds
        self._others = others
        self._recordings: deque[Take] = deque(recordings)
        #: Every stream opened so far, for inspection in tests.
        self.streams: list[FakeAudioStream] = []

    def open(self) -> FakeAudioStream:
        take = self._recordings.popleft() if self._recordings else silence(30, sample_rate=self.sample_rate)
        if isinstance(take, BaseException):
            raise take
        if isinstance(take, FakeAudioStream):
            stream = take
        else:
            stream = FakeAudioStream(take, sample_rate=self.sample_rate, block_seconds=self.block_seconds)
        self.streams.append(stream)
        return stream

    def others(self) -> str:
        return self._others


Transcript = Union[str, BaseException]
Transcriber = Callable[[bytes, int], str]


class MockSTT(SpeechToText):
    """Scripted speech recognition: returns the next transcript for each recording."""

    name = "mock"

    def __init__(
        self,
        transcripts: Iterable[Transcript] = (),
        *,
        responder: Transcriber | None = None,
        load_error: BaseException | None = None,
        model: str = "scripted",
    ) -> None:
        self.model = model
        self._transcripts: deque[Transcript] = deque(transcripts)
        self._responder = responder
        self._load_error = load_error
        self.loaded = False
        #: Every call as ``(number of audio bytes, sample rate)``.
        self.calls: list[tuple[int, int]] = []

    def load(self, notify: Notify | None = None) -> None:
        if self._load_error is not None:
            raise self._load_error
        self.loaded = True

    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        self.calls.append((len(pcm), sample_rate))
        if self._responder is not None:
            return self._responder(pcm, sample_rate)
        if not self._transcripts:
            raise VoiceError("The mock speech recognizer ran out of scripted transcripts.")
        item = self._transcripts.popleft()
        if isinstance(item, BaseException):
            raise item
        return item


class MockTTS(TextToSpeech):
    """Speech output that only records what it was asked to say."""

    name = "mock"

    def __init__(self, *, error: BaseException | None = None, voices: Iterable[str] = ()) -> None:
        self.error = error
        self._voices = list(voices)
        #: Everything spoken so far.
        self.spoken: list[str] = []

    def speak(self, text: str) -> None:
        if self.error is not None:
            raise self.error
        self.spoken.append(text)

    def voices(self) -> list[str]:
        return list(self._voices)
