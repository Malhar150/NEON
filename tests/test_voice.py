"""Voice mode logic, tested without a microphone, speakers or speech models."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from neon.confirm import is_yes
from neon.config import ConfigError
from neon.core.agent import Agent
from neon.llm.base import LLMProvider, LLMResponse, ToolCall
from neon.memory.history import ConversationMemory
from neon.skills.registry import SkillContext, SkillRegistry, discover_skills, skill
from neon.voice.assistant import VoiceAssistant
from neon.voice.devices import PushToTalk
from neon.voice.endpoint import FRAME_SAMPLES, EndpointDetector, State
from neon.voice.settings import load_voice_settings
from neon.voice.speech_text import clean_for_speech


def tone(level: float) -> np.ndarray:
    """One 80 ms frame with the given RMS loudness."""
    wave = np.sin(np.linspace(0, 60 * np.pi, FRAME_SAMPLES)) * level * np.sqrt(2)
    return wave.astype(np.int16)


SILENCE, NOISE, SPEECH = tone(20), tone(150), tone(3000)


# -- endpoint detection -------------------------------------------------------


def run(detector: EndpointDetector, frames: list[np.ndarray]) -> State:
    state = detector.state
    for frame in frames:
        state = detector.feed(frame)
        if state in (State.DONE, State.TIMEOUT):
            break
    return state


def test_speech_then_silence_ends_the_recording() -> None:
    detector = EndpointDetector()
    frames = [NOISE] * 5 + [SPEECH] * 10 + [SILENCE] * 20
    assert run(detector, frames) is State.DONE
    audio = detector.audio()
    # 10 speech frames plus up to 2 frames of pre-roll plus the silence tail.
    assert 10 * FRAME_SAMPLES <= audio.size <= 25 * FRAME_SAMPLES
    assert audio.dtype == np.int16


def test_short_pauses_do_not_end_the_recording() -> None:
    detector = EndpointDetector(silence_after=0.9)
    frames = [SPEECH] * 5 + [SILENCE] * 5 + [SPEECH] * 5  # 0.4 s pause
    assert run(detector, frames) is State.SPEAKING


def test_nobody_speaks_times_out_with_no_audio() -> None:
    detector = EndpointDetector(start_timeout=1.0)
    assert run(detector, [NOISE] * 30) is State.TIMEOUT
    assert detector.audio().size == 0


def test_loud_room_raises_the_threshold() -> None:
    detector = EndpointDetector(min_threshold=100)
    for frame in [tone(90)] * 3:
        detector.feed(frame)
    assert detector.threshold >= 250


def test_very_long_speech_is_cut_off() -> None:
    detector = EndpointDetector(max_seconds=2.0)
    assert run(detector, [SPEECH] * 100) is State.DONE


# -- speech text ----------------------------------------------------------------


def test_clean_for_speech_strips_markdown_links_and_code() -> None:
    text = "## Done!\n- **Opened** [GitHub](https://github.com)\n- see https://x.com/a\n```py\nprint(1)\n```"
    spoken = clean_for_speech(text)
    assert "*" not in spoken and "#" not in spoken and "http" not in spoken
    assert "GitHub" in spoken and "the link on screen" in spoken
    assert "code on screen" in spoken


def test_clean_for_speech_shortens_long_replies() -> None:
    spoken = clean_for_speech("This is a sentence. " * 100, max_chars=200)
    assert len(spoken) < 260 and spoken.endswith("The rest is on screen.")


# -- yes / no -------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["yes", "Yeah, do it.", "haan", "ok go ahead", "Y"])
def test_yes(answer: str) -> None:
    assert is_yes(answer)


@pytest.mark.parametrize("answer", ["", "no", "yes... no wait", "nahi", "maybe", "don't", "um"])
def test_not_yes(answer: str) -> None:
    assert not is_yes(answer)


# -- settings -------------------------------------------------------------------


def test_voice_settings(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("NEON_TTS=pyttsx3\nNEON_STT_MODEL=small.en\nNEON_FOLLOW_UP_SECONDS=0\n", encoding="utf-8")
    settings = load_voice_settings(env, environ={})
    assert (settings.tts_engine, settings.stt_model, settings.follow_up_seconds) == ("pyttsx3", "small.en", 0)
    assert settings.wake_word == "hey_jarvis"
    with pytest.raises(ConfigError):
        load_voice_settings(None, environ={"NEON_TTS": "alexa"})
    with pytest.raises(ConfigError):
        load_voice_settings(None, environ={"NEON_WAKE_THRESHOLD": "2"})


def test_push_to_talk() -> None:
    answers = iter(["", "q"])
    waiter = PushToTalk(read=lambda prompt: next(answers))
    assert waiter.wait() is True
    assert waiter.wait() is False


# -- the conversation loop ----------------------------------------------------------


class Scripted(LLMProvider):
    name = "scripted"

    def __init__(self, turns: list[LLMResponse]) -> None:
        self.turns = turns

    def chat(self, messages, tools=None) -> LLMResponse:
        return self.turns.pop(0)


class FakeEars:
    """Recorder + transcriber: each record() 'hears' the next scripted phrase (None = silence)."""

    def __init__(self, phrases: list[str | None]) -> None:
        self.phrases = phrases
        self.timeouts: list[float] = []
        self._last = ""

    def record(self, start_timeout: float = 6.0) -> np.ndarray:
        self.timeouts.append(start_timeout)
        phrase = self.phrases.pop(0) if self.phrases else None
        if phrase is None:
            return np.zeros(0, dtype=np.int16)
        self._last = phrase
        return np.ones(8000, dtype=np.int16)

    def transcribe(self, audio: np.ndarray) -> str:
        return self._last


class Mouth:
    def __init__(self) -> None:
        self.said: list[str] = []

    def speak(self, text: str) -> None:
        self.said.append(text)


class Wakes:
    def __init__(self, times: int) -> None:
        self.times = times

    def wait(self) -> bool:
        self.times -= 1
        return self.times >= 0


fired: list[str] = []


@skill(name="launch_rocket", description="Launch.", confirm="Launch the rocket?")
def launch_rocket() -> str:
    fired.append("rocket")
    return "Launched."


def make_assistant(turns, phrases, wakes=1, follow_up=4.0):
    registry = SkillRegistry()
    registry.register(launch_rocket)
    agent = Agent(Scripted(turns), registry, ConversationMemory())
    ears, mouth, lines = FakeEars(phrases), Mouth(), []
    assistant = VoiceAssistant(
        agent, Wakes(wakes), ears, ears, mouth, follow_up_seconds=follow_up, write=lines.append
    )
    return assistant, ears, mouth, lines


def test_wake_answer_follow_up_then_back_to_sleep() -> None:
    assistant, ears, mouth, lines = make_assistant(
        [LLMResponse(content="**Hello** Malhar!"), LLMResponse(content="It's sunny.")],
        ["hi neon", "how's the weather", None],
    )
    assistant.run()
    assert mouth.said == ["Neon online.", "Hello Malhar!", "It's sunny.", "Goodbye."]
    assert ears.timeouts == [6.0, 4.0, 4.0]  # first listen, then two follow-up windows
    assert "You> hi neon" in lines


def test_stop_phrase_ends_the_session() -> None:
    assistant, ears, mouth, _ = make_assistant([], ["Goodbye, Neon!"], wakes=5)
    assistant.run()
    assert mouth.said == ["Neon online.", "Goodbye."]


def test_noise_transcripts_are_ignored() -> None:
    assistant, _, mouth, _ = make_assistant([], ["Thank you."], wakes=1)
    assistant.run()
    assert mouth.said == ["Neon online.", "Goodbye."]


@pytest.mark.parametrize(("answer", "launched"), [("yes do it", True), ("no", False), (None, False)])
def test_risky_skills_are_confirmed_by_voice(answer, launched) -> None:
    fired.clear()
    assistant, _, mouth, _ = make_assistant(
        [LLMResponse(tool_calls=[ToolCall("launch_rocket", {})]), LLMResponse(content="Okay.")],
        ["launch the rocket", answer, None],
        follow_up=4.0,
    )
    assistant.run()
    assert "Launch the rocket? Say yes or no." in mouth.said
    assert fired == (["rocket"] if launched else [])


def test_voice_agent_with_real_skills_refuses_power_off_by_default(data_dir: Path) -> None:
    # Outside voice/CLI there is no confirmer, so power_off can never run silently.
    registry = discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir)))
    assert not registry.execute("power_off", {"action": "shutdown"}).ok
