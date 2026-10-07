"""What the window does, without any widgets.

:class:`Assistant` holds the conversation shown in the window, the orb's
state, the status line and the microphone button's mode. The window
(``neon/gui/window.py``) only draws these and passes clicks and keys on.

Everything slow runs on background threads: the model and the skills on one
worker (one request at a time, in order), and loading the speech model on
another. Those threads never touch the window or the conversation directly.
They post small events that :meth:`Assistant.process_events` applies on the
window's own thread, so the window never freezes and nothing is changed from
two threads at once. Tests drive the same class without any display.

Reminders, timers and alarms go off on the reminder scheduler's thread, which
calls :meth:`Assistant.notify_reminder`: that posts the message to the chat
(as an event, like everything else) and plays a sound and reads it aloud on
its own worker, one reply at a time.

Skills that change something big (closing an app, shutting down) ask a yes/no
question first. The question appears in the chat with Yes and No buttons
(:attr:`Assistant.question`), is read aloud, and, when the request was
spoken, Neon listens for the answer too. Nothing is done without a yes.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from neon.core import Agent, SkillCallRecord, TurnResult
from neon.core.confirm import parse_yes_no
from neon.gui import wording
from neon.gui.recording import MicrophoneSwitch, NotifyingSTT
from neon.gui.states import IDLE, LISTENING, SPEAKING, THINKING, StateMachine
from neon.gui.worker import BackgroundWorker, Worker
from neon.llm import Notice
from neon.logs import current_log_file, details_hint
from neon.reminders import Reminder, ReminderBook, ReminderScheduler
from neon.reminders.sound import play_chime
from neon.voice import VoiceDependencyError, VoiceSession
from neon.voice.errors import MISSING_EXTRA_MESSAGE
from neon.voice.session import HEARD_PREFIX, LISTENING as LISTENING_LINE, NO_WORDS
from neon.voice.stt import DOWNLOADING_AGAIN
from neon.voice.tts import SilentSpeech, TextToSpeech, speakable_text

log = logging.getLogger(__name__)

# Who a chat line is from.
USER = "user"
NEON = "neon"
SKILL = "skill"  # a skill Neon used while answering
INFO = "info"  # a note from the window itself
ERROR = "error"  # something went wrong; says what to do about it

# The microphone button.
MIC_READY = "ready"
MIC_LISTENING = "listening"
MIC_BUSY = "busy"  # Neon is answering
MIC_LOADING = "loading"  # the speech model is still loading
MIC_OFF = "off"  # voice input is not available (see Assistant.voice_problem)

# How the status line should look.
TONE_NORMAL = "normal"
TONE_INFO = "info"
TONE_ERROR = "error"

COMMANDS = (
    ("/help", "Show this help"),
    ("/reset", "Forget the conversation so far (your notes are kept)"),
    ("/exit", "Close the window (also /quit)"),
)

#: How long a short note (such as "Neon is answering") stays in the status line.
FLASH_SECONDS = 4.0
#: How long a yes/no question waits for an answer before it counts as a no.
QUESTION_SECONDS = 120.0

Event = Callable[[], None]
VoiceLoader = Callable[[], VoiceSession]
WorkerFactory = Callable[[str], Worker]


@dataclass(frozen=True)
class ChatMessage:
    """One line of the conversation in the window."""

    role: str
    text: str
    #: For a user message: it was spoken, not typed.
    spoken: bool = False


class Question:
    """A skill's yes/no question ("Close Notepad?"), waiting for the user's answer.

    The first answer wins, from any thread: a button, a typed "yes", or a spoken one.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        #: True for yes, False for no, None while waiting.
        self.answer: bool | None = None
        #: The user pressed the mic (or F2) to answer by voice.
        self.listen = False
        self._lock = threading.Lock()
        self._wake = threading.Event()

    @property
    def answered(self) -> bool:
        return self.answer is not None

    def resolve(self, yes: bool) -> bool:
        """Record the answer. Returns False when it had been answered already."""
        with self._lock:
            if self.answer is not None:
                return False
            self.answer = yes
        self._wake.set()
        return True

    def ask_to_listen(self) -> None:
        self.listen = True
        self._wake.set()

    def wait(self, timeout: float) -> None:
        """Wait until something happens (an answer, a mic press) or ``timeout`` seconds pass."""
        self._wake.wait(timeout)
        self._wake.clear()


class Assistant:
    """The window's logic: conversation, orb state, status line and microphone.

    Call :meth:`start` once, then :meth:`process_events` regularly (the window
    does it about 30 times a second) on the same thread that calls
    :meth:`send_text` and :meth:`toggle_listening`.
    """

    def __init__(
        self,
        agent: Agent,
        *,
        tts: TextToSpeech | None = None,
        load_voice: VoiceLoader | None = None,
        voice_problem: str = "",
        make_worker: WorkerFactory = BackgroundWorker,
        clock: Callable[[], float] = time.monotonic,
        question_seconds: float = QUESTION_SECONDS,
        reminder_book: ReminderBook | None = None,
        chime: Callable[[], None] = play_chime,
    ) -> None:
        self.agent = agent
        self.tts = tts if tts is not None else SilentSpeech()
        #: Replies are read aloud while this is true (it is turned off if speaking fails).
        self.speaking = self.tts.available
        #: Ready for push-to-talk once the speech model has loaded.
        self.voice: VoiceSession | None = None
        #: Why voice input is off, with the fix (empty while it works or is loading).
        self.voice_problem = "" if load_voice is not None else voice_problem
        self.voice_loading = load_voice is not None
        self.machine = StateMachine()
        self.messages: list[ChatMessage] = []
        #: Goes up by one whenever the conversation is cleared, so the window redraws it.
        self.epoch = 0
        #: Loudness of the microphone while listening (0 to 1), set by the recording thread.
        self.mic_level = 0.0
        #: True after /exit: the window closes itself.
        self.close_requested = False
        #: A skill's yes/no question, shown with Yes and No buttons until it is answered.
        self.question: Question | None = None
        # Skills ask their yes/no questions here (on the worker thread).
        agent.skills.context.ask = self.ask

        self._clock = clock
        self._load_voice = load_voice
        self._switch: MicrophoneSwitch | None = None
        self._events: queue.SimpleQueue[Event] = queue.SimpleQueue()
        self._turns = make_worker("neon-turns")
        self._loader = make_worker("neon-voice")
        self._alerts = make_worker("neon-alerts")  # reminder sounds and speech
        self._speech = threading.Lock()  # one reply (or reminder) is read aloud at a time
        self._chime = chime
        #: Makes reminders go off while the window is open (started by :meth:`start`).
        self.reminders = (
            ReminderScheduler(reminder_book, self.notify_reminder) if reminder_book is not None else None
        )
        self._pending = 0  # turns submitted and not yet finished
        self._detail = ""  # replaces the state's usual status text
        self._notice: tuple[str, str] | None = None  # (text, tone) for the idle status line
        self._flash: tuple[str, str, float] | None = None  # (text, tone, until): shown in any state
        self._threshold: float | None = None  # the speech threshold measured while listening
        self._loading_text = wording.VOICE_LOADING  # what voice input is doing while it gets ready
        self._loading_since = clock()
        self._download_headline: str | None = None  # set while the speech model downloads
        self._download_progress: tuple[int, float] = (0, 0.0)  # (bytes so far, seconds)
        self._question_seconds = question_seconds
        self._spoken_turn = False  # the request being answered was spoken
        self._started = False
        self._closed = False

    # -- what the window shows -------------------------------------------------

    @property
    def state(self) -> str:
        return self.machine.state

    @property
    def busy(self) -> bool:
        """A request is being answered (or waiting to be)."""
        return self._pending > 0

    @property
    def status(self) -> str:
        flash = self._current_flash()
        if flash is not None:
            return flash[0]
        if self.state == LISTENING:
            return self._detail or wording.LISTENING
        if self.question is not None and self.state == IDLE:
            return wording.ANSWER_PLEASE
        if self.state == THINKING:
            return self._detail or wording.THINKING
        if self.state == SPEAKING:
            return wording.SPEAKING
        if self._notice is not None:
            return self._notice[0]
        if self.voice is not None:
            return wording.READY_WITH_VOICE
        if self.voice_loading:
            return self.loading_status
        return wording.READY

    @property
    def status_tone(self) -> str:
        flash = self._current_flash()
        if flash is not None:
            return flash[1]
        if self.state == IDLE and self._notice is not None:
            return self._notice[1]
        return TONE_NORMAL

    @property
    def loading_status(self) -> str:
        """What voice input is doing while it gets ready (downloading, loading, ...)."""
        if self._download_headline is not None:
            done, seconds = self._download_progress
            return wording.download_status(self._download_headline, done, seconds)
        return wording.loading_status(self._loading_text, self._clock() - self._loading_since)

    @property
    def mic_mode(self) -> str:
        if self.state == LISTENING:
            return MIC_LISTENING
        if self.voice is None:
            return MIC_LOADING if self.voice_loading else MIC_OFF
        if self.question is not None and self.state == IDLE:
            return MIC_READY  # answer the question by voice
        if self.busy or self.state != IDLE:
            return MIC_BUSY
        return MIC_READY

    @property
    def mic_hint(self) -> str:
        """The microphone button's tooltip."""
        mode = self.mic_mode
        if mode == MIC_READY:
            return wording.MIC_READY
        if mode == MIC_LISTENING:
            return wording.MIC_LISTENING
        if mode == MIC_BUSY:
            return wording.MIC_BUSY
        if mode == MIC_LOADING:
            return wording.MIC_LOADING
        return self.voice_problem or "Voice input is off."

    @property
    def speech_threshold(self) -> float:
        """The microphone level that counts as speech (for the orb and the level meter).

        While listening it is the threshold measured for this recording, which
        adapts to the background noise.
        """
        if self._threshold is not None:
            return self._threshold
        if self.voice is not None:
            return self.voice.settings.threshold
        return 0.01

    # -- actions (called on the window's thread) -------------------------------

    def start(self) -> None:
        """Greet, check the model and start loading voice input in the background."""
        if self._started:
            return
        self._started = True
        welcome = wording.WELCOME_WITH_VOICE if self.voice_loading else wording.WELCOME
        self._add(NEON, welcome)
        if self.agent.provider.name == "mock":
            self._add(INFO, wording.MOCK_PROVIDER_NOTE)
        if self.voice_problem:
            self._add(INFO, self.voice_problem)
            self._notice = (wording.short_status(self.voice_problem), TONE_INFO)
        self._submit(self._check_model)
        if self._load_voice is not None:
            self._loader.submit(self._prepare_voice)
        if self.reminders is not None:
            self.reminders.start()  # late reminders go off straight away

    def send_text(self, text: str) -> bool:
        """Send a typed message (or run a /command). Returns False when there was nothing to send."""
        text = text.strip()
        if not text or self._closed:
            return False
        if text.startswith("/"):
            self._command(text)
            return True
        self._notice = None
        if self.question is not None:  # typing the answer to a question
            self._add(USER, text)
            answer = parse_yes_no(text)
            if answer is None:
                self._info(wording.ANSWER_YES_OR_NO)
            else:
                self._answer_question(answer)
            return True
        self._add(USER, text)
        if self.state == IDLE and not self.busy:
            self._go(THINKING, "")  # right away, so the orb reacts to the key press
        self._submit(lambda: self._answer(text))
        return True

    def toggle_listening(self) -> bool:
        """Start listening, or stop and send what was heard. Returns True when something happened."""
        if self._closed:
            return False
        if self.state == LISTENING:
            if self._switch is not None:
                self._switch.stop()
            return True
        mode = self.mic_mode
        if mode == MIC_OFF:
            # Say why in the chat, with the fix, every time the mic is pressed (but only once in a row).
            problem = self.voice_problem or "Voice input is off."
            if not self.messages or self.messages[-1] != ChatMessage(ERROR, problem):
                self._add(ERROR, problem)
            self._notice = (wording.short_status(problem), TONE_ERROR)
            return False
        if mode == MIC_LOADING:
            self._show_flash(wording.MIC_LOADING, TONE_INFO)
            return False
        if mode != MIC_READY or self._switch is None:
            self._show_flash(wording.MIC_BUSY, TONE_INFO)
            return False
        self._notice = None
        self._flash = None
        self._detail = ""
        self._threshold = None
        self._switch.arm()
        self.machine.go(LISTENING)  # right away, so the orb reacts to the key press
        if self.question is not None:  # the answer to a question, by voice
            self._detail = wording.SAY_YES_OR_NO
            self.question.ask_to_listen()
            return True
        self._submit(self._voice_turn)
        return True

    def answer(self, yes: bool) -> bool:
        """The Yes or No button. Returns False when there was no question."""
        if self.question is None or self._closed:
            return False
        self._add(USER, wording.YES if yes else wording.NO)
        return self._answer_question(yes)

    def ask(self, text: str) -> bool:
        """Ask a skill's yes/no question and wait for the answer (on the worker thread).

        The question is shown with Yes and No buttons and read aloud. When the
        request was spoken, Neon then listens for the answer; the mic (or F2)
        listens again at any time. No answer within ``question_seconds`` is a no.
        """
        question = Question(text)
        if self._closed:
            return False
        self._post(lambda: self._show_question(question))
        if self.speaking:
            self._post(lambda: self._go(SPEAKING))
            self._speak(text)
        self._post(lambda: self._go(IDLE))
        if self._spoken_turn and self.voice is not None:
            self._listen_for_answer(question, arm=True)
        deadline = time.monotonic() + self._question_seconds
        while not question.answered and not self._closed:
            if question.listen:
                question.listen = False
                self._listen_for_answer(question)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if question.resolve(False):
                    self._post(lambda: self._info(wording.NO_ANSWER))
                break
            question.wait(min(remaining, 0.5))
        question.resolve(False)  # closed while waiting: that is a no
        self._post(lambda: self._question_done(question))
        return question.answer is True

    def notify_reminder(self, message: str, reminder: Reminder | None = None) -> None:
        """A reminder went off (called on the scheduler's thread): show it, play a sound and say it."""
        if self._closed:
            return
        self._post(lambda: self._show_reminder(message))
        self._alerts.submit(lambda: self._ring(message))

    def report_error(self, text: str) -> None:
        """Show a problem in the chat and the status line (for the window's own errors)."""
        self._error(text)

    def process_events(self) -> bool:
        """Apply what the background threads reported. Returns True when anything changed."""
        changed = False
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return changed
            changed = True
            try:
                event()
            except Exception as exc:  # noqa: BLE001 - a bug here must not break the window
                log.error("A window event failed", exc_info=True)
                self.machine.go(IDLE)
                self._error(with_details(f"Sorry, something went wrong: {exc}"))

    def shutdown(self) -> None:
        """Stop listening and stop the workers (they are daemon threads, so nothing waits)."""
        if self._closed:
            return
        self._closed = True
        if self.question is not None:
            self.question.resolve(False)
        if self._switch is not None:
            self._switch.stop()
        if self.reminders is not None:
            self.reminders.stop()
        self._turns.stop()
        self._loader.stop()
        self._alerts.stop()

    # -- commands ---------------------------------------------------------------

    def _command(self, text: str) -> None:
        command = text.split()[0].lower()
        if command in ("/exit", "/quit"):
            self.close_requested = True
        elif command == "/help":
            self._add(NEON, self.help_text())
        elif command == "/reset":
            self._submit(self._reset)
        else:
            self._add(INFO, f"Unknown command {command}. Type /help to see the commands.")

    def help_text(self) -> str:
        lines = ["Commands:"]
        lines += [f"{name}  {description}" for name, description in COMMANDS]
        lines.append("")
        lines.append(
            f"Keys: Enter sends your message. {wording.TALK_KEYS} (or the mic button) starts listening, "
            "and again sends what you said."
        )
        lines.append("")
        lines.append("Skills Neon can use:")
        skills = list(self.agent.skills)
        if not skills:
            lines.append("(none)")
        for found in skills:
            summary = found.description.split(". ")[0].rstrip(".")
            lines.append(f"{found.name}: {summary}.")
        return "\n".join(lines)

    # -- jobs (run on the worker threads) ----------------------------------------

    def _submit(self, job: Callable[[], None]) -> None:
        self._pending += 1

        def run() -> None:
            try:
                job()
            except Exception as exc:  # noqa: BLE001 - report it, keep the window alive
                log.error("A request failed", exc_info=True)
                message = with_details(f"Sorry, something went wrong: {exc}")
                self._post(lambda: self._error(message))
                self._post(lambda: self._go(IDLE))
            finally:
                self._post(self._job_done)

        self._turns.submit(run)

    def _check_model(self) -> None:
        for warning in self.agent.provider.health_check():
            if isinstance(warning, Notice):  # a tip, such as using llama3.2 until qwen3:4b is downloaded
                self._post(lambda warning=warning: self._info(warning))
            else:
                self._post(lambda warning=warning: self._error(warning))

    def _answer(self, text: str, *, spoken: bool = False) -> None:
        self._post(lambda: self._go(THINKING, ""))
        self._spoken_turn = spoken
        result = self.agent.chat(text)
        self._post(lambda: self._show_result(result))
        if result.ok and self.speaking:
            spoken = speakable_text(result.reply)
            if spoken:
                self._post(lambda: self._go(SPEAKING))
                self._speak(spoken)
        self._post(lambda: self._go(IDLE))

    def _ring(self, message: str) -> None:
        """Play the reminder sound and read the reminder aloud (on the alerts worker)."""
        try:
            self._chime()
        except Exception:  # noqa: BLE001 - the message is shown anyway
            log.debug("Could not play the reminder sound", exc_info=True)
        if self.speaking:
            spoken = speakable_text(message)
            if spoken:
                self._speak(spoken)

    def _speak(self, text: str) -> None:
        try:
            with self._speech:
                self.tts.speak(text)
        except Exception as exc:  # noqa: BLE001 - VoiceError, or a broken voice
            log.warning("Speaking failed", exc_info=True)
            self.speaking = False
            message = f"{str(exc).strip() or type(exc).__name__} {wording.SPEAKING_OFF}"
            self._post(lambda: self._error(message))

    def _voice_turn(self) -> None:
        voice = self.voice
        heard: str | None = None
        try:
            if voice is not None:
                heard = voice.listen(self._voice_line)
        except Exception as exc:  # noqa: BLE001 - keep the window alive
            log.error("Listening failed", exc_info=True)
            message = with_details(f"Sorry, voice input failed: {exc}")
            self._post(lambda: self._error(message))
        finally:
            self.mic_level = 0.0
        if not heard:
            self._post(lambda: self._go(IDLE))
            return
        self._post(lambda: self._add(USER, heard, spoken=True))
        self._answer(heard, spoken=True)

    def _listen_for_answer(self, question: Question, *, arm: bool = False) -> None:
        """Listen for a spoken yes or no (on the worker thread)."""
        voice, switch = self.voice, self._switch
        if voice is None or switch is None or question.answered:
            return
        if arm:
            switch.arm()
            self._post(self._listening_for_answer)
        heard: str | None = None
        try:
            heard = voice.listen(self._voice_line)
        except Exception as exc:  # noqa: BLE001 - the buttons still work
            log.error("Listening for an answer failed", exc_info=True)
            message = with_details(f"Sorry, voice input failed: {exc}")
            self._post(lambda: self._error(message))
        finally:
            self.mic_level = 0.0
        if question.answered:
            return  # a button was quicker
        if heard:
            self._post(lambda: self._add(USER, heard, spoken=True))
        answer = parse_yes_no(heard)
        if answer is None:
            if heard:
                self._post(lambda: self._info(wording.ANSWER_YES_OR_NO))
            self._post(lambda: self._go(IDLE))
        elif question.resolve(answer):
            self._post(lambda: self._question_answered(question))

    def _voice_line(self, line: str) -> None:
        """What :meth:`VoiceSession.listen` reports, in the window's words."""
        text = line.strip()
        if not text or line == LISTENING_LINE or line.startswith(HEARD_PREFIX):
            return  # the orb shows that Neon is listening; what was heard becomes your message
        if line == NO_WORDS:
            self._post(lambda: self._info(wording.NO_WORDS))
        elif text.startswith("(") and text.endswith(")"):
            self._post(lambda: self._info(text[1:-1]))
        else:  # a problem, with its fix (nothing heard, no microphone, ...)
            self._post(lambda: self._error(text))

    def _prepare_voice(self) -> None:
        try:
            voice = self._load_voice() if self._load_voice is not None else None
            if voice is None:
                raise RuntimeError("no voice input")
            voice.stt.on_progress = self._downloaded
            voice.start(self._loading_line)
        except Exception as exc:  # noqa: BLE001 - a missing extra, no model, a bad device, ...
            log.warning("Voice input is not available", exc_info=True)
            problem, missing = describe_voice_problem(exc)
            if not missing:
                problem = with_details(problem)
            self._post(lambda: self._voice_failed(problem, TONE_INFO if missing else TONE_ERROR))
            return
        self._post(lambda: self._voice_ready(voice))

    def _loading_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        if text.startswith("Downloading") or text == DOWNLOADING_AGAIN:
            self._post(lambda: self._downloading(text))
        else:
            self._post(lambda: self._loading_step(wording.SPEECH_MODEL_LOADING))

    def _downloaded(self, done: int, seconds: float) -> None:
        """Download progress, from the thread that watches the download."""
        self._post(lambda: self._set_download_progress(done, seconds))

    def _reset(self) -> None:
        self.agent.reset()
        self._post(self._cleared)

    # -- events (run on the window's thread) ----------------------------------------

    def _post(self, event: Event) -> None:
        if not self._closed:
            self._events.put(event)

    def _job_done(self) -> None:
        self._pending = max(0, self._pending - 1)
        if not self._pending:
            self._end_flash(wording.MIC_BUSY)  # the microphone is ready again
            if self.state != IDLE:
                self.machine.go(IDLE)

    def _go(self, state: str, detail: str | None = None) -> None:
        if detail is not None:
            self._detail = detail
        if self.machine.go(state) and state in (IDLE, SPEAKING):
            self._detail = ""

    def _add(self, role: str, text: str, *, spoken: bool = False) -> None:
        self.messages.append(ChatMessage(role, text, spoken))

    def _show_result(self, result: TurnResult) -> None:
        for call in result.skill_calls:
            self._add(SKILL, describe_skill_call(call))
        if result.ok:
            self._add(NEON, result.reply)
        else:
            self._error(result.reply)

    def _show_reminder(self, message: str) -> None:
        self._add(NEON, message)
        self._show_flash(wording.short_status(message), TONE_INFO)

    def _info(self, text: str) -> None:
        self._add(INFO, text)
        self._notice = (wording.short_status(text), TONE_INFO)

    def _error(self, text: str) -> None:
        self._add(ERROR, text)
        self._notice = (wording.short_status(text), TONE_ERROR)

    def _show_flash(self, text: str, tone: str) -> None:
        self._flash = (text, tone, self._clock() + FLASH_SECONDS)

    def _end_flash(self, text: str) -> None:
        if self._flash is not None and self._flash[0] == text:
            self._flash = None

    def _current_flash(self) -> tuple[str, str, float] | None:
        if self._flash is not None and self._clock() >= self._flash[2]:
            self._flash = None
        return self._flash

    def _loading_step(self, text: str) -> None:
        self._loading_text = text
        self._loading_since = self._clock()
        self._download_headline = None

    def _downloading(self, headline: str) -> None:
        self._download_headline = headline
        self._download_progress = (0, 0.0)
        self._notice = None  # the status line shows how the download is going
        shown = headline[:-3] + "…" if headline.endswith("...") else headline
        self._add(INFO, f"{shown} {wording.DOWNLOAD_NOTE}")

    def _set_download_progress(self, done: int, seconds: float) -> None:
        self._download_progress = (done, seconds)

    def _voice_ready(self, voice: VoiceSession) -> None:
        self._switch = MicrophoneSwitch(voice.microphone, on_level=self._set_mic_level)
        stt = NotifyingSTT(voice.stt, self._understanding)
        self.voice = VoiceSession(self._switch, stt, voice.tts, voice.settings, on_threshold=self._set_threshold)
        self.voice_loading = False
        self._download_headline = None
        self._end_flash(wording.MIC_LOADING)
        self._add(INFO, wording.voice_ready(voice.microphone.describe()))

    def _voice_failed(self, problem: str, tone: str) -> None:
        self.voice_loading = False
        self._download_headline = None
        self._end_flash(wording.MIC_LOADING)
        self.voice_problem = problem
        self._add(INFO if tone == TONE_INFO else ERROR, problem)
        self._notice = (wording.short_status(problem), tone)

    def _show_question(self, question: Question) -> None:
        self.question = question
        self._notice = None
        self._add(NEON, question.text)

    def _answer_question(self, yes: bool) -> bool:
        question = self.question
        if question is None or not question.resolve(yes):
            return False
        self.question = None
        if self.state == LISTENING and self._switch is not None:
            self._switch.stop()  # the answer came another way: stop listening for it
        return True

    def _question_answered(self, question: Question) -> None:
        if self.question is question:
            self.question = None

    def _question_done(self, question: Question) -> None:
        self._question_answered(question)
        if self.machine.can_go(THINKING):
            self._go(THINKING, "")  # the skill carries on

    def _listening_for_answer(self) -> None:
        if self.machine.can_go(LISTENING):
            self._go(LISTENING, wording.SAY_YES_OR_NO)

    def _cleared(self) -> None:
        self.messages = []
        self.epoch += 1
        self._info(wording.CONVERSATION_CLEARED)

    def _understanding(self) -> None:
        """Called on the worker thread when the recording ends and recognition starts."""
        self.mic_level = 0.0
        self._post(lambda: self._go(THINKING, wording.UNDERSTANDING))

    def _set_mic_level(self, value: float) -> None:
        self.mic_level = value

    def _set_threshold(self, value: float) -> None:
        self._threshold = value


def with_details(message: str) -> str:
    """Add where the full details of a problem are saved (data\\neon.log)."""
    hint = details_hint(current_log_file())
    return f"{message} {hint}" if hint else message


def describe_voice_problem(exc: BaseException) -> tuple[str, bool]:
    """Why voice input is off and what to do about it, and whether the voice extra is missing."""
    if isinstance(exc, VoiceDependencyError) and str(exc) == MISSING_EXTRA_MESSAGE:
        return wording.voice_missing_message(), True
    detail = str(exc).strip() or type(exc).__name__
    return f"Voice input is off: {detail}", False


def describe_skill_call(call: SkillCallRecord) -> str:
    """A short line about a skill Neon used, such as ``calculator (2 + 3) * 4``."""
    arguments = call.arguments
    if isinstance(arguments, dict):
        values = [str(value) for value in arguments.values()]
        detail = " · ".join(values) if all(len(value) < 60 for value in values) else json.dumps(arguments)
    else:
        detail = repr(arguments)
    text = f"{call.name} · {detail}" if detail else call.name
    if len(text) > 90:
        text = text[:89].rstrip() + "…"
    if not call.result.ok:
        text += " (failed)"
    return text
