"""The sounddevice microphone, against a fake sounddevice module laid out like a Windows laptop."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from neon.voice import microphone as mic_module
from neon.voice.audio import ListenSettings, listen
from neon.voice.errors import VoiceError
from neon.voice.microphone import (
    MicrophoneInfo,
    SoundDeviceMicrophone,
    find_microphone,
    list_microphones,
    microphone_error,
)
from neon.voice.mock import silence, tone


class FakePortAudioError(Exception):
    pass


class FakeRawInputStream:
    def __init__(self, owner: FakeSoundDevice, **kwargs: Any) -> None:
        self.owner = owner
        self.kwargs = kwargs
        self.started = self.stopped = self.closed = False

    def start(self) -> None:
        if self.owner.start_error is not None:
            raise self.owner.start_error
        self.started = True
        # Deliver the prepared audio the way PortAudio does: through the callback.
        for index, block in enumerate(self.owner.blocks):
            self.kwargs["callback"](block, len(block) // 2, None, "input overflow" if index == 0 else None)

    def stop(self) -> None:
        self.stopped = True
        if self.owner.stop_error is not None:
            raise self.owner.stop_error

    def close(self) -> None:
        self.closed = True


def device(name: str, hostapi: int, inputs: int, outputs: int = 0, rate: float = 44100.0) -> dict[str, Any]:
    return {
        "name": name,
        "hostapi": hostapi,
        "max_input_channels": inputs,
        "max_output_channels": outputs,
        "default_samplerate": rate,
    }


class FakeSoundDevice:
    """Just enough of the sounddevice API for Neon."""

    PortAudioError = FakePortAudioError

    def __init__(self, *, default_input: int = 1, supported_rates: tuple[int, ...] = (16000,)) -> None:
        self.devices = [
            device("Microsoft Sound Mapper - Input", 0, 2),
            device("Microphone Array (Realtek(R) Au", 0, 2),
            device("Headset Microphone (Jabra Evol", 0, 1),
            device("Speakers (Realtek(R) Audio)", 0, 0, 2),
            device("Microphone Array (Realtek(R) Audio)", 1, 2, rate=48000.0),
            device("Speakers (Realtek(R) Audio)", 1, 0, 2, rate=48000.0),
        ]
        self.hostapis = [
            {"name": "MME", "devices": [0, 1, 2, 3], "default_input_device": default_input, "default_output_device": 3},
            {"name": "Windows WASAPI", "devices": [4, 5], "default_input_device": 4, "default_output_device": 5},
        ]
        self.default = SimpleNamespace(hostapi=0)
        self.supported_rates = supported_rates
        self.blocks: list[bytes] = []
        self.open_error: BaseException | None = None
        self.start_error: BaseException | None = None
        self.stop_error: BaseException | None = None
        self.streams: list[FakeRawInputStream] = []

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any:
        if device is None and kind is None:
            return list(self.devices)
        if device is None:
            index = self.hostapis[self.default.hostapi]["default_input_device"]
            if index < 0:
                raise FakePortAudioError("Error querying device -1")
            return self.devices[index]
        if kind == "input" and self.devices[device]["max_input_channels"] < 1:
            raise ValueError("Not an input device")
        return self.devices[device]

    def query_hostapis(self) -> list[dict[str, Any]]:
        return list(self.hostapis)

    def check_input_settings(self, **kwargs: Any) -> None:
        self.query_devices(kwargs.get("device"), "input")
        if kwargs["samplerate"] not in self.supported_rates:
            raise FakePortAudioError("Invalid sample rate [PaErrorCode -9997]")

    def RawInputStream(self, **kwargs: Any) -> FakeRawInputStream:  # noqa: N802 - mirrors sounddevice
        if self.open_error is not None:
            raise self.open_error
        stream = FakeRawInputStream(self, **kwargs)
        self.streams.append(stream)
        return stream


@pytest.fixture
def sd(monkeypatch: pytest.MonkeyPatch) -> FakeSoundDevice:
    fake = FakeSoundDevice()
    monkeypatch.setattr(mic_module, "require", lambda name: fake)
    monkeypatch.setattr(mic_module, "NO_AUDIO_TIMEOUT", 0.2)
    monkeypatch.setattr(mic_module, "_POLL_SECONDS", 0.05)
    return fake


def test_lists_the_microphones_of_the_default_driver_only(sd: FakeSoundDevice) -> None:
    assert list_microphones() == [
        MicrophoneInfo(0, "Microsoft Sound Mapper - Input", "MME", False),
        MicrophoneInfo(1, "Microphone Array (Realtek(R) Au", "MME", True),
        MicrophoneInfo(2, "Headset Microphone (Jabra Evol", "MME", False),
    ]


def test_lists_other_drivers_when_the_default_has_no_microphones(sd: FakeSoundDevice) -> None:
    for entry in sd.devices[:4]:
        entry["max_input_channels"] = 0
    found = list_microphones()
    assert [(mic.index, mic.host_api) for mic in found] == [(4, "Windows WASAPI")]


def test_no_microphones_at_all(sd: FakeSoundDevice) -> None:
    for entry in sd.devices:
        entry["max_input_channels"] = 0
    assert list_microphones() == []


def test_listing_errors_become_voice_errors(sd: FakeSoundDevice, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise FakePortAudioError("Error querying device -1")

    monkeypatch.setattr(sd, "query_devices", broken)
    with pytest.raises(VoiceError, match="No microphone was found"):
        list_microphones()


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [
        (None, None),
        ("", None),
        (2, 2),
        (4, 4),  # a WASAPI device is fine when chosen by number
        ("headset", 2),
        ("  JABRA ", 2),
        ("microphone array", 1),  # the same mic exists for MME and WASAPI: prefer the default driver
        ("Realtek(R) Audio)", 4),  # only the WASAPI name is long enough to match
    ],
)
def test_find_microphone(sd: FakeSoundDevice, wanted: int | str | None, expected: int | None) -> None:
    assert find_microphone(sd, wanted) == expected


@pytest.mark.parametrize(
    ("wanted", "message"),
    [
        (3, "NEON_MIC_DEVICE=3 is not a microphone"),
        (99, "NEON_MIC_DEVICE=99 is not a microphone"),
        ("usb", "No microphone name contains 'usb'"),
    ],
)
def test_find_microphone_errors(sd: FakeSoundDevice, wanted: int | str, message: str) -> None:
    with pytest.raises(VoiceError, match=message) as info:
        find_microphone(sd, wanted)
    assert "python cli.py --voice-check" in str(info.value)
    # The message lists the microphones, so the right one can be picked at once.
    assert (
        "Microphones: 0: Microsoft Sound Mapper - Input, 1: Microphone Array (Realtek(R) Au (default), "
        "2: Headset Microphone (Jabra Evol. Set NEON_MIC_DEVICE in .env to one of these numbers"
    ) in str(info.value)


def test_the_other_microphones(sd: FakeSoundDevice) -> None:
    assert SoundDeviceMicrophone().others() == "0: Microsoft Sound Mapper - Input, 2: Headset Microphone (Jabra Evol"
    assert SoundDeviceMicrophone("headset").others() == (
        "0: Microsoft Sound Mapper - Input, 1: Microphone Array (Realtek(R) Au (default)"
    )


def test_listing_other_microphones_never_fails(sd: FakeSoundDevice, monkeypatch: pytest.MonkeyPatch) -> None:
    microphone = SoundDeviceMicrophone()
    monkeypatch.setattr(sd, "query_hostapis", lambda: 1 / 0)
    assert microphone.others() == ""


def test_a_failing_callback_is_logged_not_raised(sd: FakeSoundDevice, caplog: pytest.LogCaptureFixture) -> None:
    sd.blocks = [tone(0.03)]
    with SoundDeviceMicrophone().open() as stream:
        callback = sd.streams[0].kwargs["callback"]
        callback(object(), 0, None, None)  # bytes(object()) fails
        assert next(iter(stream)) == tone(0.03)
    assert "The microphone callback failed" in caplog.text


def test_records_through_the_callback(sd: FakeSoundDevice) -> None:
    sd.blocks = [tone(0.03)] * 30 + [silence(0.03)] * 40
    microphone = SoundDeviceMicrophone()
    assert microphone.describe() == "Microphone Array (Realtek(R) Au (system default)"
    with microphone.open() as stream:
        assert stream.sample_rate == 16000
        recording = listen(stream, stream.sample_rate, ListenSettings())
    assert recording.heard_speech
    assert recording.stop_reason == "silence"
    raw = sd.streams[0]
    assert raw.kwargs["samplerate"] == 16000
    assert raw.kwargs["blocksize"] == 480
    assert (raw.kwargs["channels"], raw.kwargs["dtype"], raw.kwargs["device"]) == (1, "int16", None)
    assert raw.started and raw.stopped and raw.closed


def test_chosen_device_is_used(sd: FakeSoundDevice) -> None:
    microphone = SoundDeviceMicrophone("headset")
    assert microphone.device == 2
    assert microphone.describe() == "Headset Microphone (Jabra Evol"
    sd.blocks = [tone(0.03)]
    with microphone.open():
        pass
    assert sd.streams[0].kwargs["device"] == 2


def test_falls_back_to_the_device_sample_rate(sd: FakeSoundDevice) -> None:
    sd.supported_rates = (48000,)
    with SoundDeviceMicrophone(4).open() as stream:
        assert stream.sample_rate == 48000
    assert sd.streams[0].kwargs["samplerate"] == 48000
    assert sd.streams[0].kwargs["blocksize"] == 1440


def test_microphone_that_goes_quiet(sd: FakeSoundDevice) -> None:
    sd.blocks = [tone(0.03)]
    with SoundDeviceMicrophone().open() as stream:
        reader = iter(stream)
        assert next(reader) == tone(0.03)
        with pytest.raises(VoiceError, match="stopped sending audio"):
            next(reader)


def test_no_default_microphone(sd: FakeSoundDevice) -> None:
    sd.hostapis[0]["default_input_device"] = -1
    microphone = SoundDeviceMicrophone()
    assert microphone.describe() == "system default"
    with pytest.raises(VoiceError, match="No microphone was found") as info:
        microphone.open()
    # Windows has no default microphone, but there are some: name them.
    assert "Microphones: 0: Microsoft Sound Mapper - Input, 1: Microphone Array (Realtek(R) Au, 2:" in str(info.value)


def test_no_microphone_at_all(sd: FakeSoundDevice) -> None:
    sd.hostapis[0]["default_input_device"] = -1
    for entry in sd.devices:
        entry["max_input_channels"] = 0
    with pytest.raises(VoiceError, match="No microphones were found at all"):
        SoundDeviceMicrophone().open()


def test_open_failure_is_explained_and_cleaned_up(sd: FakeSoundDevice) -> None:
    sd.start_error = FakePortAudioError(
        "Error starting stream: Unanticipated host error [PaErrorCode -9999]: 'Undefined external error.'"
    )
    with pytest.raises(VoiceError, match="Privacy & security > Microphone"):
        SoundDeviceMicrophone().open()
    assert sd.streams[0].closed


def test_constructor_failure_is_explained(sd: FakeSoundDevice) -> None:
    sd.open_error = FakePortAudioError("Error opening RawInputStream: Device unavailable [PaErrorCode -9985]")
    with pytest.raises(VoiceError, match="busy or was unplugged"):
        SoundDeviceMicrophone().open()


def test_closing_never_fails(sd: FakeSoundDevice) -> None:
    sd.stop_error = FakePortAudioError("already stopped")
    stream = SoundDeviceMicrophone().open()
    stream.close()
    stream.close()
    assert sd.streams[0].closed


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Error querying device -1", "No microphone was found"),
        ("Unanticipated host error [PaErrorCode -9999]", "Let desktop apps access your microphone"),
        ("Device unavailable [PaErrorCode -9985]", "busy or was unplugged"),
        ("Invalid device [PaErrorCode -9996]", "Pick another one with NEON_MIC_DEVICE"),
        ("Invalid number of channels [PaErrorCode -9998]", "Pick another one with NEON_MIC_DEVICE"),
        ("Something odd", "Could not use the microphone (Something odd)"),
    ],
)
def test_microphone_error_messages(message: str, expected: str) -> None:
    error = microphone_error(FakePortAudioError(message))
    assert isinstance(error, VoiceError)
    assert expected in str(error)


def test_missing_sounddevice_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(VoiceError, match=r'pip install -e "\.\[voice\]"'):
        SoundDeviceMicrophone()
    with pytest.raises(VoiceError, match=r'pip install -e "\.\[voice\]"'):
        list_microphones()
