"""Decide when someone has started and finished speaking, from microphone loudness.

This is a simple energy detector: it learns the room's background noise from
the first few frames, treats anything clearly louder as speech, and ends the
recording after a short silence. It needs only numpy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 1_280  # 80 ms, the frame size openWakeWord also uses


class State(Enum):
    WAITING = "waiting"  # no speech yet
    SPEAKING = "speaking"
    DONE = "done"  # speech, then enough silence
    TIMEOUT = "timeout"  # nobody spoke in time


def rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    samples = frame.astype(np.float64)
    return float(np.sqrt(np.mean(samples * samples)))


@dataclass
class EndpointDetector:
    min_threshold: float = 400.0
    start_timeout: float = 6.0
    silence_after: float = 0.9
    max_seconds: float = 15.0
    calibration_frames: int = 3
    frame_seconds: float = FRAME_SAMPLES / SAMPLE_RATE

    state: State = field(default=State.WAITING, init=False)
    _frames: list[np.ndarray] = field(default_factory=list, init=False, repr=False)
    _noise: list[float] = field(default_factory=list, init=False, repr=False)
    _elapsed: float = field(default=0.0, init=False)
    _silence: float = field(default=0.0, init=False)
    _spoken: float = field(default=0.0, init=False)
    _speech_start: int = field(default=0, init=False)

    @property
    def threshold(self) -> float:
        floor = float(np.median(self._noise)) if self._noise else 0.0
        return max(self.min_threshold, floor * 3.0)

    def feed(self, frame: np.ndarray) -> State:
        """Add one frame of int16 audio and return the new state."""
        if self.state in (State.DONE, State.TIMEOUT):
            return self.state
        level = rms(frame)
        self._elapsed += self.frame_seconds
        self._frames.append(frame)

        if self.state is State.WAITING:
            if len(self._noise) < self.calibration_frames and level < self.min_threshold:
                self._noise.append(level)
            if level >= self.threshold:
                self.state = State.SPEAKING
                # Keep a little audio from before the speech so the first word isn't clipped.
                self._speech_start = max(0, len(self._frames) - 3)
                self._silence = 0.0
            elif self._elapsed >= self.start_timeout:
                self.state = State.TIMEOUT
            else:
                # Only a short pre-roll is needed while waiting.
                if len(self._frames) > 6:
                    self._frames.pop(0)
            return self.state

        # SPEAKING
        self._spoken += self.frame_seconds
        if level < self.threshold:
            self._silence += self.frame_seconds
            if self._silence >= self.silence_after:
                self.state = State.DONE
        else:
            self._silence = 0.0
        if self._spoken >= self.max_seconds:
            self.state = State.DONE
        return self.state

    def audio(self) -> np.ndarray:
        """The recorded speech as one int16 array (empty if nobody spoke)."""
        if self.state is State.TIMEOUT or not self._frames or self.state is State.WAITING:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self._frames[self._speech_start :]).astype(np.int16)
