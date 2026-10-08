"""Smoke tests of the real window, on a virtual display (Xvfb) when there is no other.

They are skipped, with the reason, when tkinter or a display is missing.
"""

from __future__ import annotations

import io
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Iterator

import pytest

tk = pytest.importorskip("tkinter", reason="tkinter is not installed in this Python, so the window cannot be tested")

import cli  # noqa: E402
from neon.config import Settings  # noqa: E402
from neon.core import build_agent  # noqa: E402
from neon.gui import app, theme, wording  # noqa: E402
from neon.gui.assistant import MIC_LISTENING, MIC_OFF, MIC_READY, Assistant  # noqa: E402
from neon.gui.states import IDLE, LISTENING, SPEAKING, THINKING  # noqa: E402
from neon.gui.window import NeonWindow, OrbView, orb_icon, pick_font_family  # noqa: E402
from neon.llm import LLMConnectionError, LLMProvider, MockProvider  # noqa: E402
from neon.llm.base import LLMResponse, Message, ToolSchema  # noqa: E402
from neon.pc.mock import FakeWindows  # noqa: E402
from neon.voice import VoiceSession  # noqa: E402
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS, noise, tone  # noqa: E402

pytestmark = pytest.mark.usefixtures("gui_display")

SPEECH = noise(0.4) + tone(1.2, level=0.1) + noise(2.0)
INSTALL = '.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'


@pytest.fixture
def make_window(tmp_path: Path) -> Iterator[Callable[..., NeonWindow]]:
    windows: list[NeonWindow] = []

    def make(
        *,
        provider: LLMProvider | None = None,
        tts: MockTTS | None = None,
        voice: VoiceSession | None = None,
        voice_problem: str = "",
    ) -> NeonWindow:
        agent = build_agent(
            Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider or MockProvider(), voice=True
        )
        assistant = Assistant(
            agent,
            tts=tts if tts is not None else MockTTS(),
            load_voice=(lambda: voice) if voice is not None else None,
            voice_problem=voice_problem,
        )
        try:
            root = tk.Tk(className="neon")
        except tk.TclError as exc:
            if sys.platform in ("win32", "darwin"):  # there is always a desktop: this is a real failure
                pytest.fail(f"the window did not open: {exc}")
            pytest.skip(f"cannot open a window here: {exc}")
        window = NeonWindow(root, assistant, subtitle=agent.provider.describe())
        assistant.start()
        windows.append(window)
        pump(window, 0.05)
        return window

    yield make
    for window in windows:
        window.close()


def pump(window: NeonWindow, seconds: float = 0.0, until: Callable[[], bool] | None = None, timeout: float = 10.0) -> None:
    """Let the window run, for ``seconds`` or until ``until()`` is true."""
    started = time.monotonic()
    while True:
        window.root.update()
        elapsed = time.monotonic() - started
        if until is not None:
            if until():
                return
            if elapsed > timeout:
                raise AssertionError("the window never got there")
        elif elapsed >= seconds:
            return
        time.sleep(0.005)


def idle(window: NeonWindow) -> Callable[[], bool]:
    assistant = window.assistant
    return lambda: assistant.state == IDLE and not assistant.busy and not assistant.voice_loading


def voice_session(recordings: list[bytes | BaseException], transcripts: list[str]) -> VoiceSession:
    return VoiceSession(FakeMicrophone(recordings), MockSTT(transcripts), MockTTS())


def test_the_window_opens_and_closes(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice=voice_session([], []))
    pump(window, until=idle(window))
    root = window.root
    assert root.title() == "NEON"
    assert root.winfo_width() >= window.dp(theme.MIN_WIDTH) - 2
    assert window.status_label.cget("text") == wording.READY_WITH_VOICE
    assert window.chat.item_texts()[0] == wording.WELCOME_WITH_VOICE
    assert window.mic.mode == MIC_READY
    frames = window.frames
    pump(window, 0.3)
    assert window.frames > frames  # the orb keeps moving
    window.close()
    assert window.closed
    with pytest.raises(tk.TclError):
        root.winfo_exists()
    assert not window.assistant.send_text("hello")  # the assistant has shut down
    assert window.errors == []


def test_enter_sends_and_the_reply_is_shown_and_spoken(make_window: Callable[..., NeonWindow]) -> None:
    tts = MockTTS()
    window = make_window(tts=tts)
    entry = window.prompt.entry
    entry.insert(0, "calculate 6*7")
    entry.focus_force()
    entry.event_generate("<Return>")
    pump(window, until=lambda: "6*7 = 42" in window.chat.item_texts())
    pump(window, until=idle(window))
    texts = window.chat.item_texts()
    assert texts[-3:] == ["calculate 6*7", "calculator · 6*7", "6*7 = 42"]
    assert window.prompt.text() == ""
    assert tts.spoken == ["6 times 7 = 42."]
    assert window.assistant.machine.history[-4:] == [IDLE, THINKING, SPEAKING, IDLE]
    assert window.errors == []


def test_ctrl_space_talks(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice=voice_session([SPEECH, SPEECH], ["calculate 2+2", "calculate 3+3"]))
    pump(window, until=idle(window))
    window.prompt.entry.focus_force()
    window.prompt.entry.event_generate("<Control-space>")
    pump(window, until=lambda: "2+2 = 4" in window.chat.item_texts())
    assert "calculate 2+2" in window.chat.item_texts()
    assert "spoken" in [window.chat.canvas.itemcget(item, "text") for item in window.chat.canvas.find_all() if window.chat.canvas.type(item) == "text"]
    pump(window, until=idle(window))
    # Ctrl+Space works anywhere in the window, not only in the message box.
    window.chat.canvas.focus_force()
    window.chat.canvas.event_generate("<Control-space>")
    pump(window, until=lambda: "3+3 = 6" in window.chat.item_texts())
    assert LISTENING in window.assistant.machine.history
    assert window.prompt.text() == ""  # Ctrl+Space typed nothing
    assert window.errors == []


def test_f2_talks_too(make_window: Callable[..., NeonWindow]) -> None:
    """Some Windows keyboards switch the input language with Ctrl+Space, so F2 works as well."""
    window = make_window(voice=voice_session([SPEECH, SPEECH], ["calculate 4+4", "calculate 5+4"]))
    pump(window, until=idle(window))
    window.prompt.entry.focus_force()
    window.prompt.entry.event_generate("<F2>")
    pump(window, until=lambda: "4+4 = 8" in window.chat.item_texts())
    pump(window, until=idle(window))
    window.chat.canvas.focus_force()
    window.chat.canvas.event_generate("<F2>")
    pump(window, until=lambda: "5+4 = 9" in window.chat.item_texts())
    assert window.prompt.text() == ""
    assert window.errors == []


def test_the_level_meter_shows_while_listening(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice=voice_session([], []))
    pump(window, until=idle(window))
    meter = window.meter
    canvas = meter.canvas
    assert not meter.visible
    assistant = window.assistant
    assistant.machine.go(LISTENING)  # as if a recording were running
    assistant._threshold = 0.0015
    assistant.mic_level = 0.0008  # below the speech threshold
    pump(window, 0.1)
    assert meter.visible
    assert canvas.itemcget(meter.track, "state") == "normal"
    assert canvas.itemcget(meter.bar, "fill") == theme.METER_QUIET
    quiet_end = canvas.coords(meter.bar)[2]
    mark = canvas.coords(meter.mark)[0]
    assert meter.left < quiet_end < mark  # the bar stops short of the speech mark
    assistant.mic_level = 0.02  # a voice
    pump(window, 0.1)
    assert canvas.itemcget(meter.bar, "fill") == theme.METER_SPEECH
    assert canvas.coords(meter.bar)[2] > mark
    assistant.machine.go(IDLE)
    assistant.mic_level = 0.0
    pump(window, 0.1)
    assert not meter.visible
    assert canvas.itemcget(meter.bar, "state") == "hidden"
    assert window.errors == []


def test_the_mic_button(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice=voice_session([SPEECH], ["calculate 5+5"]))
    pump(window, until=idle(window))
    assert window.mic.canvas.cget("cursor") == "hand2"
    window.mic.canvas.event_generate("<Button-1>", x=10, y=10)
    assert window.assistant.state == LISTENING or "5+5 = 10" in window.assistant.messages[-1].text
    pump(window, until=lambda: "5+5 = 10" in window.chat.item_texts())
    assert window.errors == []


def test_the_window_never_freezes_while_neon_thinks(make_window: Callable[..., NeonWindow]) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(20)
            return super().chat(messages, tools)

    window = make_window(provider=Slow())
    pump(window, until=idle(window))
    window.prompt.text_var.set("calculate 9*9")
    window.prompt.entry.event_generate("<Return>")
    frames = window.frames
    slowest = 0.0
    started = time.monotonic()
    while time.monotonic() - started < 0.8:
        before = time.monotonic()
        window.root.update()
        slowest = max(slowest, time.monotonic() - before)
        time.sleep(0.005)
    assert window.assistant.state == THINKING
    assert window.status_label.cget("text") == wording.THINKING
    assert slowest < 0.25
    assert window.frames - frames >= 8  # the orb kept moving the whole time
    release.set()
    pump(window, until=lambda: "9*9 = 81" in window.chat.item_texts())
    assert window.errors == []


def test_without_the_voice_extra_the_mic_explains_itself(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice_problem=wording.voice_missing_message(INSTALL))
    pump(window, until=idle(window))
    assert window.mic.mode == MIC_OFF
    assert window.mic.canvas.cget("cursor") == ""
    assert window.status_label.cget("text") == "Voice input needs extra packages."
    assert not window.mic.tooltip.visible
    window.mic.canvas.event_generate("<Button-1>", x=10, y=10)  # a click says why at once
    pump(window, 0.05)
    assert window.mic.tooltip.visible
    assert INSTALL in window.mic.tooltip.label.cget("text")  # type: ignore[union-attr]
    assert INSTALL in window.chat.item_texts()[-1]  # and in a red bubble, with the fix
    window.mic.canvas.event_generate("<Leave>")
    assert not window.mic.tooltip.visible
    window.prompt.entry.event_generate("<Control-space>")
    pump(window, 0.05)
    assert window.assistant.state == IDLE
    assert window.status_label.cget("text") == "Voice input needs extra packages."
    window.prompt.text_var.set("calculate 1+2")
    window.prompt.entry.event_generate("<Return>")
    pump(window, until=lambda: "1+2 = 3" in window.chat.item_texts())
    assert window.errors == []


def test_problems_show_in_the_chat_and_the_status_line(make_window: Callable[..., NeonWindow]) -> None:
    unreachable = "Can't reach Ollama at http://127.0.0.1:11434. Make sure Ollama is installed and running."
    window = make_window(provider=MockProvider(script=[LLMConnectionError(unreachable)]))
    window.prompt.text_var.set("hello")
    window.prompt.entry.event_generate("<Return>")
    pump(window, until=lambda: unreachable in window.chat.item_texts())
    pump(window, until=idle(window))
    assert window.status_label.cget("text") == "Can't reach Ollama at http://127.0.0.1:11434."
    assert window.status_label.cget("fg") == theme.ERROR_TEXT
    assert window.errors == []


def test_a_press_while_neon_answers_explains_itself(make_window: Callable[..., NeonWindow]) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(20)
            return super().chat(messages, tools)

    window = make_window(provider=Slow(), voice=voice_session([], []))
    pump(window, until=idle(window))
    window.prompt.text_var.set("hello")
    window._send()
    window.root.event_generate("<F2>")
    pump(window, 0.05)
    assert window.status_label.cget("text") == wording.MIC_BUSY
    assert window.mic.tooltip.visible
    release.set()
    pump(window, until=idle(window))
    assert window.status_label.cget("text") == wording.READY_WITH_VOICE
    assert window.errors == []


def test_no_microphone(make_window: Callable[..., NeonWindow]) -> None:
    from neon.voice.errors import VoiceError

    window = make_window(voice=voice_session([VoiceError("No microphone was found. Plug one in.")], []))
    pump(window, until=idle(window))
    window.mic.canvas.event_generate("<Button-1>", x=10, y=10)
    pump(window, until=lambda: "No microphone was found. Plug one in." in window.chat.item_texts())
    pump(window, until=idle(window))
    assert window.status_label.cget("text") == "No microphone was found."
    assert window.mic.mode == MIC_READY


def test_a_failing_handler_is_shown_not_raised(
    make_window: Callable[..., NeonWindow], capsys: pytest.CaptureFixture[str]
) -> None:
    window = make_window()

    def broken() -> None:
        raise RuntimeError("a widget broke")

    window.root.after(0, broken)
    pump(window, until=lambda: bool(window.errors))
    assert window.errors == ["RuntimeError: a widget broke"]
    assert "Sorry, something went wrong in the window: a widget broke" in window.chat.item_texts()
    assert "Traceback" not in capsys.readouterr().err


def test_ctrl_c_in_the_terminal_closes_the_window(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window()

    def interrupt() -> None:
        raise KeyboardInterrupt

    window.root.after(0, interrupt)
    started = time.monotonic()
    while not window.closed and time.monotonic() - started < 5:
        try:
            window.root.update()
        except tk.TclError:
            break
    assert window.closed


def test_slash_commands(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window()
    window.prompt.text_var.set("add note buy milk")
    window._send()
    pump(window, until=lambda: "Saved note #1: buy milk" in window.chat.item_texts())
    pump(window, until=idle(window))
    window.prompt.text_var.set("/reset")
    window._send()
    pump(window, until=lambda: window.chat.item_texts() == [wording.CONVERSATION_CLEARED])
    window.prompt.text_var.set("/exit")
    window._send()
    pump(window, until=lambda: window.closed)


def test_a_long_chat_scrolls_and_survives_resizing(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window()
    for number in range(12):
        window.prompt.text_var.set(f"calculate {number}+1")
        window._send()
    pump(window, until=lambda: "11+1 = 12" in window.chat.item_texts())
    pump(window, until=idle(window))
    chat = window.chat
    assert chat.scrollbar_shown
    assert chat.canvas.yview()[1] == pytest.approx(1.0)  # the newest message is in view
    chat.on_mouse_wheel(SimpleNamespace(num=4, delta=0))  # Linux
    pump(window, 0.05)
    after_linux = chat.canvas.yview()[0]
    assert chat.canvas.yview()[1] < 1.0
    for _ in range(4):
        chat.on_mouse_wheel(SimpleNamespace(num=None, delta=30))  # a touchpad: small amounts add up
    pump(window, 0.05)
    assert chat.canvas.yview()[0] < after_linux
    texts = chat.item_texts()
    window.root.geometry(f"{window.dp(theme.MIN_WIDTH)}x{window.dp(theme.MIN_HEIGHT)}")
    pump(window, 0.3)
    assert chat.item_texts() == texts  # re-wrapped, nothing lost
    for item in chat.canvas.find_withtag("body"):
        x1, _, x2, _ = chat.canvas.bbox(item)
        assert 0 <= x1 and x2 <= chat.canvas.winfo_width()  # nothing cut off at the sides
    assert window.errors == []


def test_a_question_shows_yes_and_no_buttons(make_window: Callable[..., NeonWindow], fake_pc: FakeWindows) -> None:
    tts = MockTTS()
    window = make_window(tts=tts)
    bar = window.question_bar
    assert not bar.visible and not bar.frame.winfo_ismapped()
    window.prompt.text_var.set("lock my laptop")
    window._send()
    pump(window, until=lambda: bar.frame.winfo_ismapped())
    assert bar.label.cget("text") == "Lock the computer now?"
    assert window.chat.item_texts()[-1] == "Lock the computer now?"
    pump(window, until=lambda: window.status_label.cget("text") == wording.ANSWER_PLEASE)
    assert fake_pc.calls == []  # nothing until the answer
    bar.yes.canvas.event_generate("<Button-1>", x=4, y=4)  # a click on Yes
    pump(window, until=idle(window))
    assert not bar.visible and not bar.frame.winfo_ismapped()
    assert fake_pc.calls == [("lock",)]
    assert window.chat.item_texts()[-3:] == [wording.YES, "power · lock", "Locked the computer."]
    assert tts.spoken == ["Lock the computer now?", "Locked the computer."]
    assert window.errors == []


def test_no_and_escape_answer_no(make_window: Callable[..., NeonWindow], fake_pc: FakeWindows) -> None:
    window = make_window()
    bar = window.question_bar
    window.prompt.text_var.set("shut down my laptop")
    window._send()
    pump(window, until=lambda: bar.frame.winfo_ismapped())
    bar.no.canvas.event_generate("<Button-1>", x=4, y=4)  # a click on No
    pump(window, until=idle(window))
    assert window.chat.item_texts()[-1] == "OK, I didn't shut down the computer."
    window.prompt.text_var.set("restart")
    window._send()
    pump(window, until=lambda: bar.frame.winfo_ismapped())
    window.root.focus_force()
    window.root.event_generate("<Escape>")
    pump(window, until=idle(window))
    assert window.chat.item_texts()[-1] == "OK, I didn't restart the computer."
    assert not bar.frame.winfo_ismapped()
    assert fake_pc.commands == []
    window.root.event_generate("<Escape>")  # with no question, Escape does nothing
    pump(window, 0.05)
    assert window.errors == []


def test_a_typed_yes_answers_the_question(make_window: Callable[..., NeonWindow], fake_pc: FakeWindows) -> None:
    window = make_window()
    window.prompt.text_var.set("sign out")
    window._send()
    pump(window, until=lambda: window.question_bar.frame.winfo_ismapped())
    window.prompt.text_var.set("yes")
    window._send()
    pump(window, until=idle(window))
    assert fake_pc.commands == [[r"C:\Windows\System32\shutdown.exe", "/l"]]
    assert window.chat.item_texts()[-1] == "Signing you out of Windows now."
    assert window.errors == []


def test_the_orb_follows_the_state(make_window: Callable[..., NeonWindow]) -> None:
    release = threading.Event()

    class Slow(MockProvider):
        def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
            release.wait(20)
            return super().chat(messages, tools)

    window = make_window(provider=Slow())
    pump(window, until=idle(window))
    canvas = window.orb_view.canvas
    assert all(canvas.itemcget(item, "state") == "hidden" for item in window.orb_view.arcs)
    window.prompt.text_var.set("hello")
    window._send()
    pump(window, 0.7)
    assert window.orb.state == THINKING
    assert any(canvas.itemcget(item, "state") == "normal" for item in window.orb_view.arcs)
    release.set()
    pump(window, until=idle(window))


def test_the_orb_draws_before_the_window_is_laid_out(make_window: Callable[..., NeonWindow]) -> None:
    """On Windows the first frames can come before Tk has given the orb's canvas a size."""
    window = make_window()
    view = OrbView(window.root, window.dp(200))  # never placed in the window, so 1x1 pixels
    canvas = view.canvas
    assert canvas.winfo_width() < 4
    view.draw(window.orb.frame(time.monotonic()))
    x0, y0, x1, y1 = (float(value) for value in canvas.coords(view.discs[0]))
    assert 0 < (x0 + x1) / 2 < canvas.winfo_reqwidth()  # centred on the size it asked for
    assert 0 < (y0 + y1) / 2 < canvas.winfo_reqheight()
    assert window.errors == []


def test_the_message_box_has_the_focus_when_the_window_opens(make_window: Callable[..., NeonWindow]) -> None:
    """Windows may open Neon behind the terminal; Neon takes the focus so typing reaches it."""
    window = make_window()
    pump(window, until=lambda: window.root.focus_get() is window.prompt.entry)
    window.prompt.text_var.set("calculate 2*21")
    window.prompt.entry.event_generate("<Return>")  # no click on the window first
    pump(window, until=lambda: "2*21 = 42" in window.chat.item_texts())
    # Only when it opens: later the focus stays where the user put it.
    window.chat.canvas.focus_force()
    pump(window, until=lambda: window.root.focus_get() is window.chat.canvas)
    window._take_focus_on_open(SimpleNamespace(widget=window.root))  # type: ignore[arg-type]
    pump(window, 0.05)
    assert window.root.focus_get() is window.chat.canvas
    assert window.errors == []


def test_listening_shows_on_the_mic_button(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window(voice=voice_session([], []))
    pump(window, until=idle(window))
    window.assistant.machine.go(LISTENING)  # as if a recording were running
    window.refresh()
    assert window.mic.mode == MIC_LISTENING
    window.mic.animate(1.0, 0.5)
    window.assistant.machine.go(IDLE)
    window.refresh()
    assert window.mic.mode == MIC_READY


def test_icon_and_fonts(make_window: Callable[..., NeonWindow]) -> None:
    window = make_window()
    icon = orb_icon(window.root, 32)
    assert (icon.width(), icon.height()) == (32, 32)
    assert pick_font_family(window.root)
    assert window.fonts.body.actual("size") == theme.BODY_SIZE or window.fonts.body.actual("size") > 0


def test_python_cli_gui_end_to_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``python cli.py --gui --provider mock``: opens, answers, and closes cleanly."""
    seen: dict[str, object] = {}

    def close_soon(window: NeonWindow) -> None:
        def step() -> None:
            if "typed" not in seen:
                seen["typed"] = True
                window.prompt.text_var.set("calculate 7*6")
                window._send()
            if "7*6 = 42" in window.chat.item_texts():
                seen["texts"] = window.chat.item_texts()
                seen["mic"] = window.mic.mode
                window.close()
                return
            window.root.after(20, step)

        window.root.after(50, step)

    real_run_gui = app.run_gui

    def run_gui(settings: Settings, *, debug: bool = False) -> int:
        return real_run_gui(settings, debug=debug, tts=MockTTS(), on_open=close_soon)

    monkeypatch.setattr(cli, "run_gui", run_gui)
    monkeypatch.setattr(app, "voice_extra_installed", lambda: False)
    monkeypatch.setenv("NEON_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = cli.main(["--env-file", str(tmp_path / "missing.env"), "--provider", "mock", "--gui"])
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "NEON v0.6.0: the window is open." in out
    assert err == ""
    assert seen["mic"] == MIC_OFF  # no voice extra in this run
    texts = seen["texts"]
    assert isinstance(texts, list) and texts[-1] == "7*6 = 42"
    assert wording.MOCK_PROVIDER_NOTE in texts
