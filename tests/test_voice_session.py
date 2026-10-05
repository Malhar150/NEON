"""VoiceSession: one push-to-talk turn and spoken replies, with fake audio and mocks."""

from __future__ import annotations

from typing import Iterable

import pytest

from neon.voice import VoiceSession
from neon.voice.audio import ListenSettings
from neon.voice.errors import VoiceError
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, Take, Transcript, noise, silence, tone
from neon.voice.session import (
    HEARD_PREFIX,
    LISTENING,
    NO_WORDS,
    NOTHING_HEARD,
    SILENT_MICROPHONE,
    STOPPED_EARLY,
)
from neon.voice.stt import SpeechToText
from neon.voice.tts import SilentSpeech, TextToSpeech

SPEECH = noise(0.4) + tone(1.2, level=0.1) + noise(2.0)


def session(
    recordings: Iterable[Take] = (),
    transcripts: Iterable[Transcript] = (),
    *,
    stt: SpeechToText | None = None,
    tts: TextToSpeech | None = None,
    settings: ListenSettings | None = None,
) -> VoiceSession:
    return VoiceSession(FakeMicrophone(recordings), stt or MockSTT(transcripts), tts or MockTTS(), settings)


def test_hears_a_request() -> None:
    voice = session([SPEECH], ["What time is it?"])
    written: list[str] = []
    assert voice.listen(written.append) == "What time is it?"
    assert written == [LISTENING, f"{HEARD_PREFIX}What time is it?"]
    stt = voice.stt
    assert isinstance(stt, MockSTT)
    pcm_bytes, rate = stt.calls[0]
    assert rate == 16000
    assert 2.5 * 32000 <= pcm_bytes <= 2.8 * 32000  # preroll + speech + one second of silence


def test_only_background_noise_says_how_loud_it_was() -> None:
    voice = session([noise(8.0)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert len(written) == 2
    assert written[1].startswith("  I didn't hear you speak: the loudest sound was 0.00")
    assert "and speech needs about 0.0" in written[1]
    assert "turn up its volume in Windows Settings > System > Sound > Input" in written[1]
    assert written[1].endswith(" Neon listened to: fake microphone.")
    assert voice.stt.calls == []  # type: ignore[attr-defined]


def test_near_silence_points_to_the_privacy_settings() -> None:
    """Windows privacy settings that block desktop apps leave only a whisper of noise."""
    voice = session([noise(8.0, level=0.0002)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == f"{NOTHING_HEARD} Neon listened to: fake microphone."
    assert NOTHING_HEARD == (
        "  I didn't hear anything. Open Windows Settings > Privacy & security > Microphone, turn on "
        "'Let desktop apps access your microphone', and check the right mic is your default input."
    )


def test_silent_microphone_points_to_the_privacy_settings() -> None:
    voice = session([silence(8.0)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == f"{SILENT_MICROPHONE} Neon listened to: fake microphone."
    assert "Let desktop apps access your microphone" in SILENT_MICROPHONE


def test_the_other_microphones_are_listed() -> None:
    microphone = FakeMicrophone([noise(8.0, level=0.0002)], others="2: Headset Microphone (Jabra Evol")
    voice = VoiceSession(microphone, MockSTT(), MockTTS())
    written: list[str] = []
    voice.listen(written.append)
    assert written[-1].endswith(
        " Neon listened to: fake microphone. Other microphones: 2: Headset Microphone (Jabra Evol. "
        "To use one, set NEON_MIC_DEVICE in .env to its number."
    )


def test_stopping_straight_away_is_not_a_problem() -> None:
    voice = session([noise(0.4)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == STOPPED_EARLY


def test_the_threshold_is_reported_while_listening() -> None:
    seen: list[float] = []
    voice = VoiceSession(
        FakeMicrophone([noise(0.5, level=0.0004) + tone(1.0, level=0.004) + noise(2.0, level=0.0004)]),
        MockSTT(["quiet but heard"]),
        MockTTS(),
        on_threshold=seen.append,
    )
    assert voice.listen(lambda line: None) == "quiet but heard"
    assert seen == [pytest.approx(0.0015)]


def test_no_words_recognized() -> None:
    voice = session([SPEECH], [""])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == NO_WORDS


def test_hitting_the_limit_is_explained() -> None:
    voice = session([tone(20.0)], ["a very long request"], settings=ListenSettings(max_seconds=5.0))
    written: list[str] = []
    assert voice.listen(written.append) == "a very long request"
    assert any("5-second limit" in line and "--voice-check" in line for line in written)


def test_microphone_errors_are_reported() -> None:
    voice = session([VoiceError("No microphone was found. Plug one in.")])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == "  No microphone was found. Plug one in."


def test_recognition_errors_are_reported() -> None:
    voice = session([SPEECH], [VoiceError("Speech recognition failed: oops")])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == "  Speech recognition failed: oops"


def test_microphone_is_closed_after_listening() -> None:
    voice = session([SPEECH], ["hi"])
    voice.listen(lambda line: None)
    microphone = voice.microphone
    assert isinstance(microphone, FakeMicrophone)
    assert microphone.streams[0].closed


def test_speaks_replies_as_plain_text() -> None:
    tts = MockTTS()
    voice = session(tts=tts)
    voice.speak("**Done.** Saved note #1: buy milk", lambda line: None)
    assert tts.spoken == ["Done. Saved note #1: buy milk."]
    voice.speak("   ", lambda line: None)
    assert len(tts.spoken) == 1


def test_speaking_failure_turns_speech_off_once() -> None:
    tts = MockTTS(error=VoiceError("Windows could not speak (no device)."))
    voice = session(tts=tts)
    written: list[str] = []
    voice.speak("one", written.append)
    voice.speak("two", written.append)
    assert written == ["  Windows could not speak (no device). Replies will only be printed from now on."]
    assert not voice.speaking


def test_no_voice_means_print_only() -> None:
    voice = session(tts=SilentSpeech("NEON_TTS=off"))
    assert not voice.speaking
    written: list[str] = []
    voice.speak("hello", written.append)
    assert written == []


def test_start_loads_the_model() -> None:
    stt = MockSTT()
    voice = session(stt=stt)
    written: list[str] = []
    voice.start(written.append)
    assert stt.loaded
    assert written == ["Loading the speech model scripted..."]
    assert voice.describe() == "Speech recognition: mock (scripted) | Voice: mock | Microphone: fake microphone"


def test_start_failure_propagates() -> None:
    voice = session(stt=MockSTT(load_error=VoiceError("download failed")))
    with pytest.raises(VoiceError, match="download failed"):
        voice.start(lambda line: None)
