"""The window's logic without any widgets: MockProvider, MockSTT, MockTTS and fake audio."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator

import pytest

from neon.config import Settings
from neon.core import DEFAULT_SYSTEM_PROMPT, SkillCallRecord, build_agent
from neon.gui import wording
from neon.gui.assistant import (
    ERROR,
    INFO,
    MIC_BUSY,
    MIC_LISTENING,
    MIC_LOADING,
    MIC_OFF,
    MIC_READY,
    NEON,
    SKILL,
    TONE_ERROR,
    TONE_INFO,
    TONE_NORMAL,
    USER,
    Assistant,
    ChatMessage,
    describe_skill_call,
    describe_voice_problem,
)
from neon.gui.states import IDLE, LISTENING, SPEAKING, THINKING
from neon.gui.worker import BackgroundWorker, InlineWorker
from neon.llm import LLMConnectionError, LLMProvider, MockProvider
from neon.llm.base import LLMResponse, Message, ToolSchema
from neon.logs import details_hint, log_file
from neon.pc.mock import FakeWindows
from neon.skills.registry import SkillResult
from neon.voice import VoiceSession
from neon.voice.audio import AudioStream, ListenSettings, Microphone
from neon.voice.errors import MISSING_EXTRA_MESSAGE, VoiceDependencyError, VoiceError
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, Take, Transcript, noise, tone
from neon.voice.tts import SilentSpeech

SPEECH = noise(0.4) + tone(1.2, level=0.1) + noise(2.0)
SHUTDOWN = r"C:\Windows\System32\shutdown.exe"
UNREACHABLE = (
    "Can't reach Ollama at http://127.0.0.1:11434. Make sure Ollama is installed and running "
    "(open the Ollama app or run 'ollama serve'), or set NEON_PROVIDER=mock in .env to try Neon "
    "without a model."
)


def voice_session(
    recordings: Iterable[Take] = (), transcripts: Iterable[Transcript] = (), *, stt: MockSTT | None = None
) -> VoiceSession:
    return VoiceSession(FakeMicrophone(recordings), stt or MockSTT(transcripts), MockTTS())


def make(
    tmp_path: Path,
    *,
    provider: LLMProvider | None = None,
    tts: MockTTS | SilentSpeech | None = None,
    voice: VoiceSession | BaseException | None = None,
    voice_problem: str = "",
    threads: bool = False,
    start: bool = True,
    question_seconds: float = 120.0,
) -> Assistant:
    """An assistant on the mock provider. Without ``threads``, jobs run inline (deterministic)."""
    agent = build_agent(
        Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider or MockProvider(), voice=True
    )
    load_voice = None
    if voice is not None:

        def load_voice() -> VoiceSession:
            if isinstance(voice, BaseException):
                raise voice
            return voice

    assistant = Assistant(
        agent,
        tts=tts if tts is not None else MockTTS(),
        load_voice=load_voice,
        voice_problem=voice_problem,
        make_worker=BackgroundWorker if threads else InlineWorker,
        question_seconds=question_seconds,
    )
    if start:
        assistant.start()
        settle(assistant)
    return assistant


def settle(assistant: Assistant, timeout: float = 10.0) -> None:
    """Apply events until every job has finished."""
    deadline = time.monotonic() + timeout
    while True:
        assistant.process_events()
        if not assistant.busy and assistant.state == IDLE and not assistant.voice_loading:
            assistant.process_events()
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"still busy: state={assistant.state} busy={assistant.busy}")
        time.sleep(0.005)


def wait_for(condition, assistant: Assistant, timeout: float = 10.0) -> None:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while not condition():
        assistant.process_events()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


def lines(assistant: Assistant, role: str | None = None) -> list[str]:
    return [message.text for message in assistant.messages if role is None or message.role == role]


# -- typing ----------------------------------------------------------------------------


def test_starts_with_a_welcome(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assert assistant.messages[0] == ChatMessage(NEON, wording.WELCOME)
    assert lines(assistant, INFO) == [wording.MOCK_PROVIDER_NOTE]
    assert assistant.state == IDLE
    assert assistant.status == wording.READY
    assert assistant.status_tone == TONE_NORMAL
    assistant.start()  # a second start does nothing
    assert len(assistant.messages) == 2


def test_a_typed_message_is_answered_and_spoken(tmp_path: Path) -> None:
    tts = MockTTS()
    assistant = make(tmp_path, tts=tts)
    assert assistant.send_text("  calculate 6*7  ")
    assert assistant.messages[-1] == ChatMessage(USER, "calculate 6*7")
    settle(assistant)
    assert assistant.messages[-2:] == [ChatMessage(SKILL, "calculator · 6*7"), ChatMessage(NEON, "6*7 = 42")]
    assert assistant.machine.history[-4:] == [IDLE, THINKING, SPEAKING, IDLE]
    assert tts.spoken == ["6 times 7 = 42."]  # read aloud naturally
    assert assistant.status == wording.READY


def test_without_a_voice_replies_are_only_shown(tmp_path: Path) -> None:
    assistant = make(tmp_path, tts=SilentSpeech("NEON_TTS=off"))
    assistant.send_text("calculate 1+1")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "1+1 = 2"
    assert SPEAKING not in assistant.machine.history


def test_the_status_line_follows_the_state(tmp_path: Path) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(10)
            return super().chat(messages, tools)

    assistant = make(tmp_path, provider=Slow(), threads=True)
    assistant.send_text("hello")
    wait_for(lambda: assistant.state == THINKING, assistant)
    assert assistant.status == wording.THINKING
    assert assistant.mic_mode == MIC_OFF  # no voice input in this test
    release.set()
    settle(assistant)
    assert assistant.status == wording.READY


def test_empty_messages_are_ignored(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    count = len(assistant.messages)
    assert not assistant.send_text("")
    assert not assistant.send_text("   \n ")
    assert len(assistant.messages) == count


def test_the_mock_provider_note_only_appears_for_the_mock(tmp_path: Path) -> None:
    class Quiet(MockProvider):
        name = "ollama"

    assistant = make(tmp_path, provider=Quiet())
    assert wording.MOCK_PROVIDER_NOTE not in lines(assistant)


# -- commands --------------------------------------------------------------------------


def test_help_lists_commands_keys_and_skills(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assistant.send_text("/help")
    help_text = lines(assistant, NEON)[-1]
    assert "/reset" in help_text and "/exit" in help_text
    assert "F2 or Ctrl+Space" in help_text
    assert "calculator:" in help_text and "add_note:" in help_text


def test_reset_clears_the_conversation_but_keeps_notes(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assistant.send_text("add note buy milk")
    settle(assistant)
    epoch = assistant.epoch
    assistant.send_text("/reset")
    settle(assistant)
    assert assistant.epoch == epoch + 1
    assert assistant.messages == [ChatMessage(INFO, wording.CONVERSATION_CLEARED)]
    assert len(assistant.agent.memory) == 0
    assistant.send_text("list my notes")
    settle(assistant)
    assert "buy milk" in lines(assistant, NEON)[-1]


def test_exit_asks_the_window_to_close(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assert not assistant.close_requested
    assistant.send_text("/quit")
    assert assistant.close_requested


def test_unknown_commands(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assistant.send_text("/dance now")
    assert lines(assistant, INFO)[-1] == "Unknown command /dance. Type /help to see the commands."


# -- push-to-talk ------------------------------------------------------------------------


def test_push_to_talk_end_to_end(tmp_path: Path, fixed_now: datetime) -> None:
    tts = MockTTS()
    voice = voice_session([SPEECH, SPEECH], ["What time is it?", "Add a note call mom tomorrow."])
    assistant = make(tmp_path, tts=tts, voice=voice)
    assert assistant.messages[0].text == wording.WELCOME_WITH_VOICE
    assert assistant.mic_mode == MIC_READY
    assert assistant.status == wording.READY_WITH_VOICE
    assert voice.stt.loaded  # type: ignore[attr-defined]

    assert assistant.toggle_listening()
    settle(assistant)
    assert ChatMessage(USER, "What time is it?", spoken=True) in assistant.messages
    assert lines(assistant, NEON)[-1].startswith("It is Sunday, 4 October 2026, 18:30 local time")
    assert assistant.machine.history[-5:] == [IDLE, LISTENING, THINKING, SPEAKING, IDLE]

    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "Saved note #1: call mom tomorrow."
    assert len(tts.spoken) == 2
    assert [rate for _, rate in voice.stt.calls] == [16000, 16000]  # type: ignore[attr-defined]
    assert all(stream.closed for stream in voice.microphone.streams)  # type: ignore[attr-defined]
    # The window asks for short, speakable replies when it can speak.
    assert assistant.agent.system_prompt != DEFAULT_SYSTEM_PROMPT


def test_nothing_heard_is_a_red_bubble_with_the_fix(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=voice_session([noise(8.0)]))
    assistant.toggle_listening()
    settle(assistant)
    problem = lines(assistant, ERROR)[-1]
    assert problem.startswith("I didn't hear you speak: the loudest sound was 0.00")
    assert "turn up its volume in Windows Settings > System > Sound > Input" in problem
    assert problem.endswith("Neon listened to: fake microphone.")
    assert assistant.status == "I didn't hear you speak: the loudest sound was 0.0032, and speech needs about 0.0088."
    assert assistant.status_tone == TONE_ERROR
    assert not lines(assistant, USER)
    assert assistant.machine.history[-2:] == [LISTENING, IDLE]
    assert assistant.mic_mode == MIC_READY


def test_a_blocked_microphone_points_to_the_privacy_settings(tmp_path: Path) -> None:
    microphone = FakeMicrophone([noise(8.0, level=0.0002)], others="2: Headset Microphone (Jabra Evol")
    assistant = make(tmp_path, voice=VoiceSession(microphone, MockSTT(), MockTTS()))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == (
        "I didn't hear anything. Open Windows Settings > Privacy & security > Microphone, turn on "
        "'Let desktop apps access your microphone', and check the right mic is your default input. "
        "Neon listened to: fake microphone. Other microphones: 2: Headset Microphone (Jabra Evol. "
        "To use one, set NEON_MIC_DEVICE in .env to its number."
    )
    assert assistant.status == "I didn't hear anything."
    assert assistant.status_tone == TONE_ERROR


def test_a_quiet_laptop_microphone_is_heard(tmp_path: Path) -> None:
    """Speech below the 0.01 setting is found, because the threshold follows the room."""
    quiet = noise(0.5, level=0.0004) + tone(1.0, level=0.004) + noise(2.0, level=0.0004)
    assistant = make(tmp_path, voice=voice_session([quiet], ["calculate 2+5"]))
    assert assistant.speech_threshold == 0.01  # before listening: the setting
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "2+5 = 7"
    assert assistant.speech_threshold == pytest.approx(0.0015)  # what this room needed


def test_stopping_at_once_is_not_an_error(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=voice_session([noise(0.3)]))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, INFO)[-1] == "Stopped listening before you said anything."
    assert not lines(assistant, ERROR)


def test_no_words_recognized(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=voice_session([SPEECH], [""]))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, INFO)[-1] == wording.NO_WORDS
    assert not lines(assistant, USER)


def test_no_microphone(tmp_path: Path) -> None:
    problem = VoiceError("No microphone was found. Plug one in, then restart Neon. Run: python cli.py --voice-check")
    assistant = make(tmp_path, voice=voice_session([problem, SPEECH], ["calculate 2+2"]))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == str(problem)
    assert assistant.status == "No microphone was found."
    assert assistant.status_tone == TONE_ERROR
    assert assistant.state == IDLE
    # Plugging one in and trying again works.
    assert assistant.mic_mode == MIC_READY
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "2+2 = 4"
    assert assistant.status_tone == TONE_NORMAL


def test_an_unexpected_microphone_failure(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=voice_session([OSError("device vanished")]))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == "Sorry, voice input failed: device vanished"
    assert assistant.state == IDLE
    assert assistant.mic_level == 0.0


def test_the_listening_limit_is_mentioned(tmp_path: Path) -> None:
    voice = VoiceSession(FakeMicrophone([tone(30.0)]), MockSTT(["calculate 2*21"]), MockTTS(), ListenSettings(max_seconds=15.0))
    assistant = make(tmp_path, voice=voice)
    assistant.toggle_listening()
    settle(assistant)
    assert any(line.startswith("Stopped listening at the 15-second limit") for line in lines(assistant, INFO))
    assert lines(assistant, NEON)[-1] == "2*21 = 42"


def test_recognition_errors(tmp_path: Path) -> None:
    stt = MockSTT([VoiceError("Speech recognition failed: out of memory")])
    assistant = make(tmp_path, voice=voice_session([SPEECH], stt=stt))
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == "Speech recognition failed: out of memory"
    assert assistant.machine.history[-3:] == [LISTENING, THINKING, IDLE]


class SlowStream(AudioStream):
    """A microphone that keeps sending speech in real time until it is closed."""

    sample_rate = 16000

    def __init__(self) -> None:
        self.closed = False
        self.blocks = 0

    def __iter__(self) -> Iterator[bytes]:
        while not self.closed:
            self.blocks += 1
            yield tone(0.03, level=0.08)
            time.sleep(0.005)

    def close(self) -> None:
        self.closed = True


class SlowMicrophone(Microphone):
    name = "slow"

    def __init__(self) -> None:
        self.streams: list[SlowStream] = []

    def open(self) -> SlowStream:
        self.streams.append(SlowStream())
        return self.streams[-1]


def test_pressing_again_stops_listening_and_sends(tmp_path: Path) -> None:
    microphone = SlowMicrophone()
    stt = MockSTT(["calculate 3*3"])
    voice = VoiceSession(microphone, stt, MockTTS(), ListenSettings(max_seconds=60, no_speech_seconds=60, silence_seconds=30))
    assistant = make(tmp_path, voice=voice, threads=True)
    assert assistant.toggle_listening()
    assert assistant.state == LISTENING  # right away, before any audio
    assert assistant.mic_mode == MIC_LISTENING
    assert assistant.mic_hint == wording.MIC_LISTENING
    wait_for(lambda: assistant.mic_level > 0.05, assistant)  # the orb can follow the voice
    wait_for(lambda: microphone.streams[0].blocks > 15, assistant)  # about half a second of speech
    assert assistant.toggle_listening()  # stop: "that's all"
    settle(assistant)
    assert ChatMessage(USER, "calculate 3*3", spoken=True) in assistant.messages
    assert lines(assistant, NEON)[-1] == "3*3 = 9"
    assert microphone.streams[0].closed
    assert assistant.mic_level == 0.0
    assert stt.calls and stt.calls[0][0] < 60 * 32000
    assert THINKING in assistant.machine.history


def test_understanding_shows_while_recognizing(tmp_path: Path) -> None:
    release = threading.Event()
    seen: list[str] = []

    class SlowSTT(MockSTT):
        def transcribe(self, pcm: bytes, sample_rate: int) -> str:
            release.wait(10)
            return super().transcribe(pcm, sample_rate)

    assistant = make(tmp_path, voice=voice_session([SPEECH], stt=SlowSTT(["hello"])), threads=True)
    assistant.toggle_listening()
    wait_for(lambda: assistant.state == THINKING, assistant)
    seen.append(assistant.status)
    release.set()
    settle(assistant)
    assert seen == [wording.UNDERSTANDING]


# -- voice input not available ---------------------------------------------------------------


def test_pressing_the_mic_while_voice_is_off_says_why_in_red(tmp_path: Path) -> None:
    problem = wording.voice_missing_message('.venv\\Scripts\\python.exe -m pip install -e ".[voice]"')
    assistant = make(tmp_path, voice_problem=problem)
    assert not assistant.toggle_listening()
    assert assistant.messages[-1] == ChatMessage(ERROR, problem)
    assert not assistant.toggle_listening()  # pressing again does not repeat it
    assert lines(assistant, ERROR) == [problem]
    assistant.send_text("hello")
    settle(assistant)
    assistant.toggle_listening()  # but after other messages it is said again
    assert lines(assistant, ERROR) == [problem, problem]


def test_pressing_the_mic_while_neon_answers_says_so(tmp_path: Path) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(10)
            return super().chat(messages, tools)

    assistant = make(tmp_path, provider=Slow(), voice=voice_session([SPEECH], ["hi"]), threads=True)
    assistant.send_text("hello")
    assert not assistant.toggle_listening()
    assert assistant.status == wording.MIC_BUSY  # even while the orb is thinking
    assert assistant.status_tone == TONE_INFO
    release.set()
    settle(assistant)
    assert assistant.status == wording.READY_WITH_VOICE  # gone once the mic is ready again


def test_short_notes_go_away_by_themselves(tmp_path: Path) -> None:
    now = [100.0]
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=MockProvider(), voice=True)
    assistant = Assistant(
        agent, tts=MockTTS(), load_voice=lambda: voice_session(), make_worker=InlineWorker, clock=lambda: now[0]
    )
    assert assistant.status == wording.VOICE_LOADING
    now[0] += 7
    assert assistant.status == f"{wording.VOICE_LOADING} (7 s)"  # a slow step shows it is still going
    assert not assistant.toggle_listening()
    assert assistant.status == wording.MIC_LOADING
    now[0] += 5
    assert assistant.status == f"{wording.VOICE_LOADING} (12 s)"


def test_the_first_download_shows_its_progress(tmp_path: Path) -> None:
    release = threading.Event()
    progress: list = []

    class Downloading(MockSTT):
        def load(self, notify=None):  # type: ignore[no-untyped-def]
            notify("Downloading the speech model (first time only, about 145 MB)...")
            progress.append(self.on_progress)
            self.on_progress(0, 3.0)
            release.wait(10)
            super().load(notify)

    assistant = make(tmp_path, voice=voice_session(stt=Downloading()), threads=True, start=False)
    assistant.start()
    wait_for(lambda: assistant.status == "Downloading the speech model (first time only, about 145 MB)… 3 s", assistant)
    assert lines(assistant, INFO)[-1] == (
        f"Downloading the speech model (first time only, about 145 MB)… {wording.DOWNLOAD_NOTE}"
    )
    progress[0](37_400_000, 9.0)
    wait_for(lambda: assistant.status.endswith("… 37 MB so far"), assistant)
    assert assistant.status_tone == TONE_NORMAL
    release.set()
    settle(assistant)
    assert assistant.status == wording.READY_WITH_VOICE


def test_voice_ready_names_the_microphone(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=voice_session())
    assert lines(assistant, INFO)[-1] == wording.voice_ready("fake microphone")
    assert "NEON_MIC_DEVICE" in lines(assistant, INFO)[-1]


def test_problems_point_to_the_log_file(tmp_path: Path) -> None:
    with log_file(tmp_path / "data") as path:
        assert path is not None
        assistant = make(tmp_path, voice=voice_session([OSError("device vanished")]))
        assistant.toggle_listening()
        settle(assistant)
        hint = details_hint(path)
    assert lines(assistant, ERROR)[-1] == f"Sorry, voice input failed: device vanished {hint}"
    saved = path.read_text(encoding="utf-8")
    assert "Listening failed" in saved
    assert "OSError: device vanished" in saved and "Traceback" in saved


def test_voice_problems_while_loading_point_to_the_log_file(tmp_path: Path) -> None:
    with log_file(tmp_path / "data") as path:
        assistant = make(tmp_path, voice=VoiceError("Could not load the speech model base.en (bad file)."))
        hint = details_hint(path)
    assert assistant.voice_problem == f"Voice input is off: Could not load the speech model base.en (bad file). {hint}"
    assert path is not None and "Could not load the speech model" in path.read_text(encoding="utf-8")


def test_voice_extra_missing_disables_the_mic_but_typing_works(tmp_path: Path) -> None:
    problem = wording.voice_missing_message('.venv\\Scripts\\python.exe -m pip install -e ".[voice]"')
    assistant = make(tmp_path, voice_problem=problem)
    assert assistant.mic_mode == MIC_OFF
    assert '.venv\\Scripts\\python.exe -m pip install -e ".[voice]"' in assistant.mic_hint
    assert lines(assistant, INFO)[-1] == problem
    assert assistant.status == "Voice input needs extra packages."
    assert assistant.messages[0].text == wording.WELCOME
    assert not assistant.toggle_listening()
    assert assistant.state == IDLE
    assert assistant.status_tone == TONE_ERROR
    assistant.send_text("calculate 2+3")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "2+3 = 5"


def test_voice_extra_missing_found_while_loading(tmp_path: Path) -> None:
    assistant = make(tmp_path, voice=VoiceDependencyError(MISSING_EXTRA_MESSAGE))
    assert assistant.mic_mode == MIC_OFF
    assert assistant.voice_problem == wording.voice_missing_message()
    assert assistant.messages[-1] == ChatMessage(INFO, wording.voice_missing_message())
    assert assistant.status_tone == TONE_INFO


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (VoiceError("Could not download the speech model base.en (offline)."), "Voice input is off: Could not download the speech model base.en (offline)."),
        (VoiceDependencyError("The voice package 'sounddevice' is installed but could not be loaded (PortAudio library not found)."), "Voice input is off: The voice package 'sounddevice' is installed but could not be loaded (PortAudio library not found)."),
        (RuntimeError(""), "Voice input is off: RuntimeError"),
    ],
)
def test_voice_problems_while_loading(tmp_path: Path, error: BaseException, expected: str) -> None:
    assistant = make(tmp_path, voice=error)
    assert assistant.mic_mode == MIC_OFF
    assert assistant.mic_hint == expected
    assert lines(assistant, ERROR)[-1] == expected
    assert assistant.status_tone == TONE_ERROR
    assistant.send_text("calculate 1+2")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "1+2 = 3"


def test_describe_voice_problem() -> None:
    assert describe_voice_problem(VoiceDependencyError(MISSING_EXTRA_MESSAGE)) == (wording.voice_missing_message(), True)
    assert describe_voice_problem(VoiceError("bad device")) == ("Voice input is off: bad device", False)


def test_the_mic_waits_while_the_speech_model_loads(tmp_path: Path) -> None:
    release = threading.Event()

    class SlowLoad(MockSTT):
        def load(self, notify=None):  # type: ignore[no-untyped-def]
            if notify is not None:
                notify("Downloading the speech model base.en (about 145 MB). This happens only once...")
            release.wait(10)
            super().load(notify)

    assistant = make(tmp_path, voice=voice_session([SPEECH], stt=SlowLoad(["hi"])), threads=True, start=False)
    assert assistant.mic_mode == MIC_LOADING
    assert assistant.status == wording.VOICE_LOADING
    assistant.start()
    wait_for(lambda: any(line.startswith("Downloading") for line in lines(assistant, INFO)), assistant)
    assert assistant.status.startswith("Downloading the speech model")
    assert not assistant.toggle_listening()
    assert assistant.status == wording.MIC_LOADING
    assert assistant.mic_hint == wording.MIC_LOADING
    # Typing works while the model loads.
    assistant.send_text("calculate 4*4")
    wait_for(lambda: "4*4 = 16" in lines(assistant, NEON), assistant)
    release.set()
    settle(assistant)
    assert assistant.mic_mode == MIC_READY
    assert assistant.status == wording.READY_WITH_VOICE


def test_loading_message_goes_away_when_ready(tmp_path: Path) -> None:
    class Notifying(MockSTT):
        def load(self, notify=None):  # type: ignore[no-untyped-def]
            super().load(notify)

    voice = voice_session(stt=Notifying())
    assistant = make(tmp_path, voice=voice, start=False)
    assistant.start()
    settle(assistant)
    assert assistant.status == wording.READY_WITH_VOICE  # "Loading the speech model..." was replaced


def test_the_mic_is_busy_while_neon_answers(tmp_path: Path) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(10)
            return super().chat(messages, tools)

    assistant = make(tmp_path, provider=Slow(), voice=voice_session([SPEECH], ["hi"]), threads=True)
    assistant.send_text("hello")
    assert assistant.mic_mode == MIC_BUSY
    assert assistant.mic_hint == wording.MIC_BUSY
    assert not assistant.toggle_listening()
    release.set()
    settle(assistant)
    assert assistant.mic_mode == MIC_READY


# -- errors -------------------------------------------------------------------------------------


def test_ollama_not_running(tmp_path: Path) -> None:
    class Offline(MockProvider):
        name = "ollama"

        def health_check(self) -> list[str]:
            return [UNREACHABLE]

    tts = MockTTS()
    assistant = make(tmp_path, provider=Offline(script=[LLMConnectionError(UNREACHABLE)]), tts=tts)
    assert lines(assistant, ERROR) == [UNREACHABLE]  # found at start-up
    assert assistant.status == "Can't reach Ollama at http://127.0.0.1:11434."
    assert assistant.status_tone == TONE_ERROR
    assistant.send_text("hello")
    settle(assistant)
    assert lines(assistant, ERROR) == [UNREACHABLE, UNREACHABLE]
    assert not lines(assistant, NEON)[1:]  # no reply bubble, only the welcome
    assert tts.spoken == []  # problems are shown, not read out
    assert assistant.state == IDLE


def test_unexpected_errors_keep_the_window_alive(tmp_path: Path) -> None:
    assistant = make(tmp_path, provider=MockProvider(script=[RuntimeError("boom"), "Still here."]))
    assistant.send_text("hello")
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == "Sorry, something went wrong: boom"
    assert assistant.state == IDLE
    assert not assistant.busy
    assistant.send_text("again")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "Still here."


def test_speaking_failure_turns_speaking_off(tmp_path: Path) -> None:
    tts = MockTTS(error=VoiceError("Windows could not speak (no audio device)."))
    assistant = make(tmp_path, tts=tts)
    assistant.send_text("calculate 1+1")
    settle(assistant)
    assert lines(assistant, ERROR)[-1] == f"Windows could not speak (no audio device). {wording.SPEAKING_OFF}"
    assert not assistant.speaking
    assistant.send_text("calculate 2+2")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "2+2 = 4"
    assert assistant.machine.history[-2:] == [THINKING, IDLE]  # no more speaking


def test_a_broken_event_is_reported_not_raised(tmp_path: Path) -> None:
    assistant = make(tmp_path)

    def broken() -> None:
        raise ValueError("bad event")

    assistant._post(broken)
    assert assistant.process_events()
    assert lines(assistant, ERROR)[-1] == "Sorry, something went wrong: bad event"
    assert assistant.state == IDLE


def test_report_error(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assistant.report_error("Sorry, something went wrong in the window: oops")
    assert assistant.messages[-1] == ChatMessage(ERROR, "Sorry, something went wrong in the window: oops")
    assert assistant.status_tone == TONE_ERROR
    assistant.send_text("hello")  # the next action clears the problem from the status line
    settle(assistant)
    assert assistant.status_tone == TONE_NORMAL


# -- threads -------------------------------------------------------------------------------------


def test_sending_never_waits_for_the_model(tmp_path: Path) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(10)
            return super().chat(messages, tools)

    assistant = make(tmp_path, provider=Slow(), threads=True)
    started = time.monotonic()
    assert assistant.send_text("calculate 5*5")
    assert assistant.state == THINKING  # right away
    assert assistant.send_text("calculate 6*6")  # queued behind the first
    for _ in range(20):
        assistant.process_events()
        time.sleep(0.005)
    assert time.monotonic() - started < 0.5
    assert assistant.busy
    assert assistant.state == THINKING
    release.set()
    settle(assistant)
    assert lines(assistant, NEON)[-2:] == ["5*5 = 25", "6*6 = 36"]
    assert lines(assistant, USER) == ["calculate 5*5", "calculate 6*6"]


def test_the_model_and_skills_run_off_the_calling_thread(tmp_path: Path) -> None:
    threads: list[str] = []

    class Recording(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            threads.append(threading.current_thread().name)
            return super().chat(messages, tools)

    assistant = make(tmp_path, provider=Recording(), threads=True)
    assistant.send_text("hello")
    settle(assistant)
    assert threads == ["neon-turns"]


def test_shutdown_stops_listening_and_ignores_late_results(tmp_path: Path) -> None:
    microphone = SlowMicrophone()
    voice = VoiceSession(microphone, MockSTT(["hi"]), MockTTS(), ListenSettings(max_seconds=60, no_speech_seconds=60, silence_seconds=30))
    assistant = make(tmp_path, voice=voice, threads=True)
    assistant.toggle_listening()
    wait_for(lambda: bool(microphone.streams) and microphone.streams[0].blocks > 3, assistant)
    assistant.shutdown()
    assistant.shutdown()  # twice is fine
    deadline = time.monotonic() + 5
    while not microphone.streams[0].closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert microphone.streams[0].closed
    count = len(assistant.messages)
    time.sleep(0.1)
    assistant.process_events()
    assert len(assistant.messages) == count
    assert not assistant.send_text("hello")
    assert not assistant.toggle_listening()


# -- yes/no questions (closing an app, locking, shutting down) -----------------------------------
# A question waits on the worker thread for the answer, so these tests use real threads.


def asking(assistant: Assistant) -> None:
    """Wait until a question is on screen and Neon waits for the answer."""
    wait_for(lambda: assistant.question is not None and assistant.state == IDLE, assistant)


def test_a_question_waits_for_the_yes_button(tmp_path: Path, fake_pc: FakeWindows) -> None:
    tts = MockTTS()
    assistant = make(tmp_path, tts=tts, threads=True)
    assistant.send_text("lock my laptop")
    asking(assistant)
    assert assistant.question is not None and assistant.question.text == "Lock the computer now?"
    assert lines(assistant, NEON)[-1] == "Lock the computer now?"
    assert assistant.status == wording.ANSWER_PLEASE
    assert tts.spoken == ["Lock the computer now?"]  # read aloud too
    assert fake_pc.calls == []  # nothing is done before the answer

    assert assistant.answer(True)
    settle(assistant)
    assert assistant.question is None
    assert fake_pc.calls == [("lock",)]
    assert lines(assistant, USER)[-1] == wording.YES
    assert lines(assistant, SKILL)[-1] == "power · lock"
    assert lines(assistant, NEON)[-1] == "Locked the computer."
    assert tts.spoken == ["Lock the computer now?", "Locked the computer."]
    assert not assistant.answer(True)  # there is no question any more


def test_the_no_button_does_nothing(tmp_path: Path, fake_pc: FakeWindows) -> None:
    assistant = make(tmp_path, threads=True)
    assistant.send_text("shut down my laptop")
    asking(assistant)
    assert assistant.answer(False)
    settle(assistant)
    assert lines(assistant, USER)[-1] == wording.NO
    assert lines(assistant, SKILL)[-1] == "power · shutdown (failed)"
    assert lines(assistant, NEON)[-1] == "OK, I didn't shut down the computer."
    assert fake_pc.commands == []


def test_the_answer_can_be_typed(tmp_path: Path, fake_pc: FakeWindows) -> None:
    assistant = make(tmp_path, threads=True)
    assistant.send_text("restart my computer")
    asking(assistant)
    assert assistant.send_text("maybe")  # unclear: the question stays
    assert lines(assistant, INFO)[-1] == wording.ANSWER_YES_OR_NO
    assert assistant.question is not None
    assert fake_pc.commands == []
    assert assistant.send_text("yes please")
    settle(assistant)
    assert fake_pc.commands == [[SHUTDOWN, "/r", "/t", "0"]]
    assert lines(assistant, NEON)[-1] == "Restarting the computer now."


def test_closing_an_app_asks_first(tmp_path: Path, fake_pc: FakeWindows) -> None:
    from neon.pc.apps import CLOSE_SCRIPT, WINDOWS_SCRIPT

    fake_pc.answers[WINDOWS_SCRIPT] = '[{"id": 101, "name": "notepad", "title": "Untitled - Notepad"}]'
    fake_pc.answers[CLOSE_SCRIPT] = "1 1"
    assistant = make(tmp_path, threads=True)
    assistant.send_text("close notepad")
    asking(assistant)
    assert assistant.question is not None and assistant.question.text == "Close Notepad?"
    assert fake_pc.scripts == [WINDOWS_SCRIPT]  # it only looked
    assistant.answer(True)
    settle(assistant)
    assert fake_pc.scripts == [WINDOWS_SCRIPT, CLOSE_SCRIPT]
    assert fake_pc.values() == {"NEON_CLOSE_IDS": "101"}
    assert lines(assistant, NEON)[-1] == "Closed Notepad."


def test_a_spoken_request_is_answered_by_voice(tmp_path: Path, fake_pc: FakeWindows) -> None:
    tts = MockTTS()
    voice = voice_session([SPEECH, SPEECH], ["Lock my laptop.", "Yes."])
    assistant = make(tmp_path, tts=tts, voice=voice, threads=True)
    assert assistant.toggle_listening()
    settle(assistant)
    assert ChatMessage(USER, "Lock my laptop.", spoken=True) in assistant.messages
    assert ChatMessage(USER, "Yes.", spoken=True) in assistant.messages  # Neon listened for the answer
    assert fake_pc.calls == [("lock",)]
    assert lines(assistant, NEON)[-1] == "Locked the computer."
    assert tts.spoken == ["Lock the computer now?", "Locked the computer."]
    assert assistant.machine.history.count(LISTENING) == 2
    assert assistant.question is None


def test_a_spoken_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    voice = voice_session([SPEECH, SPEECH], ["Shut down the computer.", "No, don't."])
    assistant = make(tmp_path, voice=voice, threads=True)
    assistant.toggle_listening()
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "OK, I didn't shut down the computer."
    assert fake_pc.commands == []


def test_an_unclear_spoken_answer_leaves_the_buttons(tmp_path: Path, fake_pc: FakeWindows) -> None:
    voice = voice_session([SPEECH, SPEECH], ["Sign me out.", "Banana."])
    assistant = make(tmp_path, voice=voice, threads=True)
    assistant.toggle_listening()
    wait_for(lambda: "Banana." in lines(assistant, USER) and assistant.state == IDLE, assistant)
    assert lines(assistant, INFO)[-1] == wording.ANSWER_YES_OR_NO
    assert assistant.question is not None  # still waiting: a button, a typed answer or the mic
    assert assistant.mic_mode == MIC_READY
    assert fake_pc.commands == []
    assistant.answer(False)
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "OK, I didn't sign you out."
    assert fake_pc.commands == []


def test_the_mic_answers_a_typed_request(tmp_path: Path, fake_pc: FakeWindows) -> None:
    voice = voice_session([SPEECH], ["yes"])
    assistant = make(tmp_path, voice=voice, threads=True)
    assistant.send_text("lock my laptop")
    asking(assistant)
    assert voice.microphone.streams == []  # a typed request: Neon doesn't listen by itself
    assert assistant.mic_mode == MIC_READY
    assert assistant.toggle_listening()
    assert assistant.state == LISTENING
    assert assistant.status == wording.SAY_YES_OR_NO
    settle(assistant)
    assert ChatMessage(USER, "yes", spoken=True) in assistant.messages
    assert fake_pc.calls == [("lock",)]


class RequestThenSlow(Microphone):
    """The spoken request from a recording, then a microphone that keeps hearing speech until stopped."""

    name = "slow"

    def __init__(self, request: bytes) -> None:
        self.request = FakeMicrophone([request])
        self.slow = SlowMicrophone()

    def open(self) -> AudioStream:
        return self.request.open() if not self.request.streams else self.slow.open()


def test_a_button_ends_the_listening_for_the_answer(tmp_path: Path, fake_pc: FakeWindows) -> None:
    microphone = RequestThenSlow(SPEECH)
    settings = ListenSettings(max_seconds=60, no_speech_seconds=60, silence_seconds=30)
    voice = VoiceSession(microphone, MockSTT(["Lock my laptop.", "hmm"]), MockTTS(), settings)
    assistant = make(tmp_path, voice=voice, threads=True)
    assistant.toggle_listening()
    wait_for(lambda: assistant.question is not None and bool(microphone.slow.streams), assistant)
    wait_for(lambda: assistant.state == LISTENING, assistant)
    assert assistant.status == wording.SAY_YES_OR_NO
    assert assistant.answer(True)  # quicker than saying it
    settle(assistant)
    assert microphone.slow.streams[0].closed  # Neon stopped listening
    assert fake_pc.calls == [("lock",)]
    assert "hmm" not in lines(assistant, USER)  # what was heard after the click is ignored
    assert lines(assistant, NEON)[-1] == "Locked the computer."


def test_no_answer_in_time_is_a_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    assistant = make(tmp_path, threads=True, question_seconds=0.2)
    assistant.send_text("sign out")
    settle(assistant)
    assert wording.NO_ANSWER in lines(assistant, INFO)
    assert lines(assistant, NEON)[-1] == "OK, I didn't sign you out."
    assert assistant.question is None
    assert fake_pc.commands == []


def test_closing_the_window_during_a_question_is_a_no(tmp_path: Path, fake_pc: FakeWindows) -> None:
    assistant = make(tmp_path, threads=True)
    assistant.send_text("shut down")
    asking(assistant)
    assistant.shutdown()
    memory = assistant.agent.memory
    deadline = time.monotonic() + 10
    while memory.messages[-1].get("role") != "assistant" or memory.messages[-1].get("tool_calls"):
        assert time.monotonic() < deadline, "the skill never finished"
        time.sleep(0.01)
    assert memory.messages[-1]["content"] == "OK, I didn't shut down the computer."
    assert fake_pc.commands == []


def test_answering_without_a_question(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assert not assistant.answer(True)
    assert not assistant.answer(False)
    assert lines(assistant, USER) == []


# -- small helpers ---------------------------------------------------------------------------------


def test_describe_skill_call() -> None:
    ok = SkillResult(ok=True, output="20")
    assert describe_skill_call(SkillCallRecord("calculator", {"expression": "(2 + 3) * 4"}, ok)) == "calculator · (2 + 3) * 4"
    assert describe_skill_call(SkillCallRecord("get_datetime", {}, ok)) == "get_datetime"
    failed = SkillResult(ok=False, output="Error: nope")
    assert describe_skill_call(SkillCallRecord("add_note", "not json", failed)) == "add_note · 'not json' (failed)"
    long = describe_skill_call(SkillCallRecord("add_note", {"text": "x" * 200}, ok))
    assert len(long) <= 90 and long.endswith("…")


# -- reminders and the model check (Stage 5) ------------------------------------------------------


def test_a_reminder_is_shown_chimed_and_spoken(tmp_path: Path) -> None:
    tts = MockTTS()
    assistant = make(tmp_path, tts=tts)
    chimes: list[str] = []
    assistant._chime = lambda: chimes.append("ding")
    assistant.notify_reminder("Reminder: drink water.")
    assistant.process_events()
    assert lines(assistant, NEON)[-1] == "Reminder: drink water."
    assert assistant.status == "Reminder: drink water."
    assert assistant.status_tone == TONE_INFO
    assert chimes == ["ding"]
    assert tts.spoken[-1] == "Reminder: drink water."


def test_a_reminder_with_speaking_off_still_chimes(tmp_path: Path) -> None:
    chimes: list[str] = []
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=MockProvider(), voice=False)
    assistant = Assistant(agent, tts=SilentSpeech(), make_worker=InlineWorker, chime=lambda: chimes.append("ding"))
    assistant.start()
    assistant.notify_reminder("Time's up! Your timer for 5 minutes is done.")
    settle(assistant)
    assert lines(assistant, NEON)[-1] == "Time's up! Your timer for 5 minutes is done."
    assert chimes == ["ding"]


def test_a_broken_chime_does_not_hide_the_reminder(tmp_path: Path) -> None:
    tts = MockTTS()
    assistant = make(tmp_path, tts=tts)

    def broken() -> None:
        raise OSError("no sound card")

    assistant._chime = broken
    assistant.notify_reminder("Reminder: stretch.")
    assistant.process_events()
    assert lines(assistant, NEON)[-1] == "Reminder: stretch."
    assert tts.spoken[-1] == "Reminder: stretch."


def test_no_reminders_after_closing(tmp_path: Path) -> None:
    assistant = make(tmp_path)
    assistant.shutdown()
    assistant.notify_reminder("Reminder: too late.")
    assistant.process_events()
    assert "Reminder: too late." not in lines(assistant)


def test_reminders_go_off_in_the_window(tmp_path: Path) -> None:
    from datetime import timedelta

    from neon.reminders import REMINDER, ReminderBook

    book = ReminderBook(tmp_path / "data" / "reminders.json")
    due = datetime.now().astimezone() - timedelta(hours=2)
    book.add(REMINDER, "call mom", due, due)
    tts = MockTTS()
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=MockProvider(), voice=True)
    assistant = Assistant(agent, tts=tts, make_worker=BackgroundWorker, reminder_book=book, chime=lambda: None)
    assert assistant.reminders is not None
    assistant.start()  # starts the scheduler: the late reminder goes off at once, on its thread
    try:
        wait_for(lambda: any("call mom" in text for text in lines(assistant, NEON)), assistant)
        message = next(text for text in lines(assistant, NEON) if "call mom" in text)
        assert message.startswith("Sorry, this one is late (it was due at ")
        assert message.endswith("Reminder: call mom.")
        wait_for(lambda: message in tts.spoken, assistant)
    finally:
        assistant.shutdown()
    assert assistant.reminders.join(10)
    assert book.all() == []


def test_falling_back_to_another_model_is_a_note_not_an_error(tmp_path: Path) -> None:
    from neon.llm import Notice

    note = (
        "The model qwen3:4b isn't downloaded yet, so Neon is using llama3.2 for now. "
        "For smarter answers, run: ollama pull qwen3:4b"
    )

    class FellBack(MockProvider):
        name = "ollama"

        def health_check(self) -> list[str]:
            return [Notice(note)]

    assistant = make(tmp_path, provider=FellBack())
    assert lines(assistant, INFO)[-1] == note
    assert lines(assistant, ERROR) == []
    assert assistant.status_tone == TONE_INFO
