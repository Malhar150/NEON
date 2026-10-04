"""VoiceSession: one push-to-talk turn and spoken replies, with fake audio and mocks."""

from __future__ import annotations

from typing import Iterable

import pytest

from neon.voice import VoiceSession
from neon.voice.audio import ListenSettings
from neon.voice.errors import VoiceError
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, Take, Transcript, noise, silence, tone
from neon.voice.session import HEARD_PREFIX, LISTENING, NO_WORDS, NOTHING_HEARD, SILENT_MICROPHONE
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


def test_nothing_heard() -> None:
    voice = session([noise(8.0)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written == [LISTENING, NOTHING_HEARD]
    assert voice.stt.calls == []  # type: ignore[attr-defined]


def test_silent_microphone_points_to_the_privacy_settings() -> None:
    voice = session([silence(8.0)])
    written: list[str] = []
    assert voice.listen(written.append) is None
    assert written[-1] == SILENT_MICROPHONE
    assert "Let desktop apps access your microphone" in SILENT_MICROPHONE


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
