"""Push-to-talk in the window: a microphone that can be switched off mid-recording."""

from __future__ import annotations

import threading
from typing import Iterator

import pytest

from neon.gui.recording import MicrophoneSwitch, NotifyingSTT
from neon.voice.audio import AudioStream, ListenSettings, Microphone, listen
from neon.voice.errors import VoiceError
from neon.voice.mock import FakeMicrophone, MockSTT, noise, tone


class EndlessStream(AudioStream):
    """A microphone that never stops on its own (like a real one)."""

    sample_rate = 16000

    def __init__(self, block: bytes) -> None:
        self.block = block
        self.blocks = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        while not self.closed:
            self.blocks += 1
            yield self.block

    def close(self) -> None:
        self.closed = True


class EndlessMicrophone(Microphone):
    name = "endless"

    def __init__(self) -> None:
        self.streams: list[EndlessStream] = []

    def open(self) -> EndlessStream:
        stream = EndlessStream(tone(0.03, level=0.1))
        self.streams.append(stream)
        return stream


def test_audio_passes_through_and_levels_are_reported() -> None:
    levels: list[float] = []
    switch = MicrophoneSwitch(FakeMicrophone([tone(0.3, level=0.1)]), on_level=levels.append)
    switch.arm()
    with switch.open() as stream:
        assert stream.sample_rate == 16000
        audio = b"".join(stream)
    assert len(audio) == len(tone(0.3, level=0.1))
    assert len(levels) == 11  # ten blocks, then 0.0 when the stream closes
    assert all(level == pytest.approx(0.1, abs=0.01) for level in levels[:-1])
    assert levels[-1] == 0.0


def test_stop_ends_the_recording_at_once_but_keeps_what_was_said() -> None:
    microphone = EndlessMicrophone()
    switch = MicrophoneSwitch(microphone)
    switch.arm()
    stream = switch.open()
    blocks = []
    for block in stream:
        blocks.append(block)
        if len(blocks) == 20:
            switch.stop()
    stream.close()
    assert len(blocks) == 20
    assert microphone.streams[0].closed
    assert switch.stopped


def test_stop_from_another_thread_ends_listen() -> None:
    switch = MicrophoneSwitch(EndlessMicrophone())
    switch.arm()
    timer = threading.Timer(0.2, switch.stop)
    timer.start()
    try:
        with switch.open() as stream:
            recording = listen(stream, stream.sample_rate, ListenSettings(max_seconds=1e9, no_speech_seconds=1e9))
    finally:
        timer.cancel()
    assert recording.heard_speech
    assert recording.stop_reason == "end_of_stream"


def test_stopped_before_opening_delivers_nothing() -> None:
    switch = MicrophoneSwitch(FakeMicrophone([tone(1.0), tone(0.3)]))
    switch.arm()
    switch.stop()
    with switch.open() as stream:
        assert list(stream) == []
    switch.arm()  # the next recording works again
    assert not switch.stopped
    with switch.open() as stream:
        assert b"".join(stream) == tone(0.3)


def test_arm_starts_a_fresh_recording() -> None:
    switch = MicrophoneSwitch(FakeMicrophone([noise(0.1), tone(0.1)]))
    switch.stop()
    switch.arm()
    with switch.open() as stream:
        assert b"".join(stream) == noise(0.1)


def test_opening_errors_pass_through() -> None:
    switch = MicrophoneSwitch(FakeMicrophone([VoiceError("No microphone was found.")]))
    with pytest.raises(VoiceError, match="No microphone was found"):
        switch.open()


def test_describe_is_the_real_microphone() -> None:
    switch = MicrophoneSwitch(FakeMicrophone(others="2: Headset Microphone"))
    assert switch.describe() == "fake microphone"
    assert switch.name == "fake microphone"
    assert switch.others() == "2: Headset Microphone"


def test_notifying_stt_reports_and_delegates() -> None:
    calls: list[str] = []
    inner = MockSTT(["hello"])
    stt = NotifyingSTT(inner, lambda: calls.append("started"))
    assert stt.describe() == "mock (scripted)"
    assert stt.model == "scripted"
    stt.load(calls.append)
    assert inner.loaded
    assert stt.transcribe(b"\x00\x00" * 1600, 16000) == "hello"
    assert calls == ["started"]
    assert inner.calls == [(3200, 16000)]
