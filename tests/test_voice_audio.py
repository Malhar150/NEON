"""Silence detection and recording, driven by fake audio (no microphone needed)."""

from __future__ import annotations

import pytest

from neon.config import VoiceSettings
from neon.voice.audio import (
    STOP_END_OF_STREAM,
    STOP_FIXED_LENGTH,
    STOP_MAX_LENGTH,
    STOP_NO_SPEECH,
    STOP_SILENCE,
    ListenSettings,
    Recording,
    level,
    listen,
    record,
    speech_thresholds,
)
from neon.voice.mock import FakeAudioStream, FakeMicrophone, noise, silence, tone

RATE = 16000


def stream(pcm: bytes, *, sample_rate: int = RATE, block_seconds: float = 0.03) -> FakeAudioStream:
    return FakeAudioStream(pcm, sample_rate=sample_rate, block_seconds=block_seconds)


def run(pcm: bytes, settings: ListenSettings | None = None, **kwargs: float) -> tuple[Recording, FakeAudioStream]:
    fake = stream(pcm, **kwargs)  # type: ignore[arg-type]
    return listen(fake, fake.sample_rate, settings or ListenSettings()), fake


def test_level_of_known_signals() -> None:
    assert level(b"") == 0.0
    assert level(b"\x01") == 0.0  # half a sample is ignored
    assert level(silence(0.1)) == 0.0
    assert level(tone(0.5, level=0.2)) == pytest.approx(0.2, abs=0.005)
    assert level(noise(0.5, level=0.003)) == pytest.approx(0.003, rel=0.1)
    assert level(b"\xff\x7f" * 100) == pytest.approx(32767 / 32768)


def test_stops_after_a_second_of_silence() -> None:
    speech = tone(1.0)
    recording, fake = run(speech + silence(3.0))
    assert recording.stop_reason == STOP_SILENCE
    assert recording.heard_speech
    # One second of speech plus about one second of silence, not the full four seconds.
    assert 1.95 <= recording.duration <= 2.1
    assert fake.blocks_read < len(speech + silence(3.0)) // fake.block_bytes
    assert recording.peak_level == pytest.approx(0.2, abs=0.01)


def test_pauses_shorter_than_the_silence_limit_do_not_stop_recording() -> None:
    words = tone(0.6) + noise(0.5) + tone(0.6) + noise(0.7) + tone(0.4)
    recording, _ = run(words + noise(3.0))
    assert recording.stop_reason == STOP_SILENCE
    assert recording.duration >= 2.8 + 0.95


@pytest.mark.parametrize("silence_seconds", [0.5, 2.0])
def test_silence_length_is_configurable(silence_seconds: float) -> None:
    settings = ListenSettings(silence_seconds=silence_seconds)
    recording, _ = run(tone(1.0) + noise(5.0), settings)
    assert recording.stop_reason == STOP_SILENCE
    assert recording.duration == pytest.approx(1.0 + silence_seconds, abs=0.1)


def test_hard_cap_on_recording_length() -> None:
    recording, fake = run(tone(20.0))
    assert recording.stop_reason == STOP_MAX_LENGTH
    assert recording.heard_speech
    assert recording.duration == pytest.approx(15.0, abs=0.03)
    assert fake.blocks_read == 500


def test_cap_is_configurable_and_also_applies_to_noisy_rooms() -> None:
    settings = ListenSettings(max_seconds=4.0)
    recording, _ = run(noise(2.0, level=0.05) + tone(5.0), settings)
    assert recording.stop_reason == STOP_MAX_LENGTH
    assert recording.duration <= 4.0 + 0.3  # the preroll may add a little before the onset


def test_gives_up_when_nobody_speaks() -> None:
    recording, _ = run(noise(10.0))
    assert recording.stop_reason == STOP_NO_SPEECH
    assert not recording.heard_speech
    assert recording.duration == pytest.approx(5.0, abs=0.03)
    assert recording.background_level == pytest.approx(0.003, rel=0.25)


def test_a_short_click_is_not_speech() -> None:
    recording, _ = run(noise(0.5) + tone(0.06, level=0.5) + noise(6.0))
    assert not recording.heard_speech
    assert recording.stop_reason == STOP_NO_SPEECH


def test_sound_close_to_the_background_noise_is_not_speech() -> None:
    hum = noise(1.0) + tone(3.0, level=0.005) + noise(5.0)  # background noise is about 0.003
    recording = run(hum)[0]
    assert not recording.heard_speech
    assert recording.threshold == pytest.approx(0.0085, abs=0.0006)  # three times the noise
    # NEON_SPEECH_THRESHOLD is the most Neon ever asks for: lowering it makes Neon keener.
    assert run(hum, ListenSettings(threshold=0.002))[0].heard_speech


def test_a_quiet_laptop_microphone_is_heard() -> None:
    """A normal voice on a quiet microphone stays below 0.01, the default threshold."""
    recording, _ = run(noise(0.5, level=0.0004) + tone(1.0, level=0.004) + noise(3.0, level=0.0004))
    assert recording.heard_speech
    assert recording.stop_reason == STOP_SILENCE
    assert recording.threshold == pytest.approx(0.0015)  # the lowest it goes
    assert recording.duration == pytest.approx(0.3 + 1.0 + 1.0, abs=0.1)


def test_speech_that_starts_at_once_is_still_found() -> None:
    """Talking before the background noise was measured: found once a pause shows the noise."""
    recording, _ = run(tone(1.0, level=0.004) + noise(4.0, level=0.0004))
    assert recording.heard_speech
    assert recording.stop_reason == STOP_SILENCE
    assert recording.pcm.startswith(tone(1.0, level=0.004)[:960])
    assert recording.duration == pytest.approx(2.0, abs=0.1)


def test_soft_word_endings_do_not_cut_the_sentence_short() -> None:
    soft_ending = tone(1.5, level=0.0045)  # under the start threshold, over the hold level
    recording, _ = run(noise(0.5, level=0.002) + tone(0.5, level=0.05) + soft_ending + noise(3.0, level=0.002))
    assert recording.stop_reason == STOP_SILENCE
    assert recording.duration == pytest.approx(0.3 + 0.5 + 1.5 + 1.0, abs=0.1)


def test_the_threshold_is_reported_as_it_is_measured() -> None:
    seen: list[float] = []
    fake = stream(tone(1.0, level=0.004) + noise(4.0, level=0.0004))
    recording = listen(fake, RATE, ListenSettings(), on_threshold=seen.append)
    assert seen[0] == 0.01  # while the voice hid the noise
    assert seen[-1] == pytest.approx(0.0015)
    assert recording.threshold == seen[-1]


def test_calibration_can_be_turned_off() -> None:
    settings = ListenSettings(calibration_seconds=0)
    quiet = noise(0.5, level=0.0004) + tone(1.0, level=0.004) + noise(6.0, level=0.0004)
    recording, _ = run(quiet, settings)
    assert not recording.heard_speech
    assert recording.threshold == 0.01


def test_speech_thresholds() -> None:
    settings = ListenSettings()
    assert speech_thresholds(0.0, settings) == (0.0015, 0.0009)  # digital silence
    assert speech_thresholds(0.001, settings) == pytest.approx((0.003, 0.002))
    assert speech_thresholds(0.05, settings) == (0.01, 0.01)  # louder than the setting: the setting
    assert speech_thresholds(0.001, ListenSettings(calibration_seconds=0)) == pytest.approx((0.01, 0.006))


def test_leading_silence_is_trimmed_but_the_first_word_is_kept() -> None:
    recording, _ = run(silence(2.0) + tone(0.5) + silence(2.0))
    assert recording.heard_speech
    # About 0.3 s of preroll + 0.5 s of speech + 1 s of silence.
    assert recording.duration == pytest.approx(1.8, abs=0.1)
    kept = recording.pcm
    assert level(kept[: int(0.25 * RATE) * 2]) == 0.0  # the preroll is the silence before the word
    assert level(kept[int(0.35 * RATE) * 2 : int(0.75 * RATE) * 2]) > 0.1


def test_speech_right_at_the_start_keeps_everything() -> None:
    recording, _ = run(tone(0.5) + silence(2.0))
    assert recording.pcm.startswith(tone(0.5)[:960])


def test_end_of_stream() -> None:
    recording, _ = run(tone(0.5))
    assert recording.stop_reason == STOP_END_OF_STREAM
    assert recording.heard_speech
    assert recording.duration == pytest.approx(0.5, abs=0.03)

    empty, _ = run(b"")
    assert (empty.stop_reason, empty.heard_speech, empty.pcm, empty.peak_level) == (
        STOP_END_OF_STREAM,
        False,
        b"",
        0.0,
    )


def test_other_sample_rates_and_block_sizes() -> None:
    for rate, block in ((48000, 0.02), (44100, 0.05), (8000, 0.1)):
        audio = tone(1.0, sample_rate=rate) + silence(3.0, sample_rate=rate)
        fake = stream(audio, sample_rate=rate, block_seconds=block)
        recording = listen(fake, rate, ListenSettings())
        assert recording.stop_reason == STOP_SILENCE
        assert recording.sample_rate == rate
        assert recording.duration == pytest.approx(2.0, abs=0.15)


def test_tiny_and_empty_blocks_are_skipped() -> None:
    blocks = [b"", b"\x00", *[tone(0.03)] * 10, *[silence(0.03)] * 40]
    recording = listen(iter(blocks), RATE, ListenSettings())
    assert recording.stop_reason == STOP_SILENCE


def test_invalid_sample_rate() -> None:
    with pytest.raises(ValueError):
        listen(iter([]), 0, ListenSettings())
    with pytest.raises(ValueError):
        record(iter([]), -1, 3.0)


def test_record_a_fixed_length() -> None:
    fake = stream(noise(1.0) + tone(4.0))
    recording = record(fake, RATE, 3.0)
    assert recording.stop_reason == STOP_FIXED_LENGTH
    assert recording.duration == pytest.approx(3.0, abs=0.03)
    assert recording.peak_level == pytest.approx(0.2, abs=0.01)
    assert recording.background_level == pytest.approx(0.003, rel=0.3)
    assert not recording.heard_speech

    short = record(stream(tone(1.0)), RATE, 3.0)
    assert short.stop_reason == STOP_END_OF_STREAM
    assert short.duration == pytest.approx(1.0, abs=0.03)


def test_recording_duration_with_an_odd_sample_rate() -> None:
    assert Recording(b"\x00" * 3200, 16000, True, STOP_SILENCE).duration == 0.1
    assert Recording(b"\x00" * 10, 0, True, STOP_SILENCE).duration == 0.0


def test_listen_settings_from_voice_settings() -> None:
    voice = VoiceSettings(silence_seconds=1.5, max_listen_seconds=20, speech_threshold=0.02)
    settings = ListenSettings.from_voice_settings(voice)
    assert (settings.silence_seconds, settings.max_seconds, settings.threshold) == (1.5, 20, 0.02)
    assert ListenSettings.from_voice_settings(VoiceSettings()) == ListenSettings()


def test_fake_microphone_plays_each_recording_once_then_silence() -> None:
    microphone = FakeMicrophone([tone(0.1), RuntimeError("unplugged")])
    with microphone.open() as first:
        assert b"".join(first) == tone(0.1)
    assert first.closed
    with pytest.raises(RuntimeError, match="unplugged"):
        microphone.open()
    later = microphone.open()
    assert level(next(iter(later))) == 0.0
    assert len(microphone.streams) == 2


def test_closing_a_fake_stream_stops_it() -> None:
    fake = stream(tone(1.0))
    blocks = iter(fake)
    next(blocks)
    fake.close()
    assert list(blocks) == []


def test_fake_stream_can_fail_at_the_end() -> None:
    fake = FakeAudioStream(tone(0.1), sample_rate=RATE, block_seconds=0.03, error=OSError("gone"))
    with pytest.raises(OSError, match="gone"):
        list(fake)
