"""Push-to-talk for the window: a microphone that can be switched off mid-recording.

The window reuses :class:`neon.voice.VoiceSession` for listening. It wraps the
session's microphone in a :class:`MicrophoneSwitch`, so that pressing the mic
button (or F2, or Ctrl+Space) a second time ends the recording at once, and so that
the orb can follow the loudness of your voice. :class:`NotifyingSTT` reports
when the recording has ended and speech recognition starts.
"""

from __future__ import annotations

import threading
from typing import Callable, Iterator

from neon.voice.audio import AudioStream, Microphone, level
from neon.voice.stt import Notify, SpeechToText

LevelCallback = Callable[[float], None]


class SwitchedStream(AudioStream):
    """An open microphone that stops delivering audio once the switch is turned off."""

    def __init__(
        self,
        stream: AudioStream,
        stop: threading.Event,
        on_level: LevelCallback | None = None,
    ) -> None:
        self.stream = stream
        self.sample_rate = stream.sample_rate
        self._stop = stop
        self._on_level = on_level

    def __iter__(self) -> Iterator[bytes]:
        if self._stop.is_set():
            return
        for block in self.stream:
            if self._stop.is_set():
                return
            if self._on_level is not None:
                self._on_level(level(block))
            yield block
            if self._stop.is_set():
                return

    def close(self) -> None:
        try:
            self.stream.close()
        finally:
            if self._on_level is not None:
                self._on_level(0.0)


class MicrophoneSwitch(Microphone):
    """Wraps a microphone so a recording can be ended early from another thread.

    Call :meth:`arm` before each recording and :meth:`stop` to end it. Audio
    recorded before :meth:`stop` is kept, so "stop" means "that's all, go
    ahead", not "cancel".
    """

    def __init__(self, microphone: Microphone, *, on_level: LevelCallback | None = None) -> None:
        self.microphone = microphone
        self.name = microphone.name
        self.on_level = on_level
        self._stop = threading.Event()

    def arm(self) -> None:
        """Get ready for the next recording."""
        self._stop.clear()

    def stop(self) -> None:
        """End the current recording (safe to call from any thread, and more than once)."""
        self._stop.set()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def open(self) -> AudioStream:
        return SwitchedStream(self.microphone.open(), self._stop, self.on_level)

    def describe(self) -> str:
        return self.microphone.describe()

    def others(self) -> str:
        return self.microphone.others()


class NotifyingSTT(SpeechToText):
    """A speech recognizer that announces when it starts working on a recording."""

    def __init__(self, stt: SpeechToText, on_transcribe: Callable[[], None]) -> None:
        self.stt = stt
        self.name = stt.name
        self.model = stt.model
        self.on_transcribe = on_transcribe

    def load(self, notify: Notify | None = None) -> None:
        self.stt.load(notify)

    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        self.on_transcribe()
        return self.stt.transcribe(pcm, sample_rate)

    def describe(self) -> str:
        return self.stt.describe()
