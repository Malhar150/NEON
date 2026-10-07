"""Start the window: ``python cli.py --gui``.

tkinter (Python's own GUI toolkit) is imported here, when the window opens,
so the rest of Neon works on a Python without it.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from types import ModuleType
from typing import Any, Callable

from neon import __version__
from neon.config import Settings
from neon.core import build_agent
from neon.gui import wording
from neon.gui.assistant import Assistant
from neon.llm import LLMProvider, create_provider
from neon.reminders import book_for
from neon.voice import VoiceSession, create_voice_session
from neon.voice.tts import TextToSpeech, create_tts

log = logging.getLogger(__name__)

TKINTER_MISSING_MESSAGE = (
    "The window needs tkinter, which comes with Python but is missing from this one. "
    "On Windows, run the Python installer again, choose Modify and tick 'tcl/tk and IDLE'; "
    "on Ubuntu or Debian run: sudo apt install python3-tk"
)
#: Packages that voice input needs (the voice extra). Checked without importing them.
VOICE_MODULES = ("faster_whisper", "sounddevice", "numpy")


class GuiDependencyError(Exception):
    """tkinter is missing. ``str(error)`` is one line with the fix."""


def load_toolkit() -> tuple[ModuleType, Any]:
    """tkinter and the window class, or :class:`GuiDependencyError` with the fix."""
    try:
        tkinter = importlib.import_module("tkinter")
        importlib.import_module("_tkinter")
        window = importlib.import_module("neon.gui.window")
    except ImportError as exc:
        if exc.name not in ("tkinter", "_tkinter"):
            raise
        raise GuiDependencyError(TKINTER_MISSING_MESSAGE) from exc
    return tkinter, window.NeonWindow


def voice_extra_installed() -> bool:
    """True when the voice packages are installed (they are not imported here: that is slow)."""
    for module in VOICE_MODULES:
        try:
            if sys.modules.get(module, "") is None or importlib.util.find_spec(module) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def run_gui(
    settings: Settings,
    *,
    debug: bool = False,
    provider: LLMProvider | None = None,
    tts: TextToSpeech | None = None,
    load_voice: Callable[[], VoiceSession] | None = None,
    on_open: Callable[[Any], None] | None = None,
) -> int:
    """Open the window and run it until it is closed. Returns the exit code.

    ``provider``, ``tts`` and ``load_voice`` replace the real ones (tests use
    the mocks); ``on_open`` is called with the window once it is built.
    """
    try:
        tk, window_class = load_toolkit()
    except GuiDependencyError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if tts is None:
        tts = create_tts(settings.voice)
    voice_problem = ""
    if load_voice is None:
        if voice_extra_installed():
            load_voice = lambda: create_voice_session(settings)  # noqa: E731
        else:
            voice_problem = wording.voice_missing_message()

    try:
        agent = build_agent(
            settings,
            provider=provider if provider is not None else create_provider(settings),
            voice=tts.available,
        )
    except Exception as exc:  # noqa: BLE001 - show a message, not a traceback
        log.error("Neon could not start", exc_info=True)
        if debug:
            raise
        print(f"Could not start Neon: {exc}", file=sys.stderr)
        return 1

    try:
        assistant = Assistant(
            agent,
            tts=tts,
            load_voice=load_voice,
            voice_problem=voice_problem,
            reminder_book=book_for(settings.data_dir),
        )
        return _run_window(tk, window_class, assistant, debug=debug, on_open=on_open)
    finally:
        agent.provider.close()


def _run_window(
    tk: ModuleType,
    window_class: Any,
    assistant: Assistant,
    *,
    debug: bool,
    on_open: Callable[[Any], None] | None,
) -> int:
    _use_sharp_text_on_windows()
    try:
        root = tk.Tk(className="neon")
    except tk.TclError as exc:
        log.error("The window could not open", exc_info=True)
        if debug:
            raise
        print(_no_window_message(exc), file=sys.stderr)
        return 1

    window = None
    try:
        window = window_class(root, assistant, subtitle=assistant.agent.provider.describe())
        _use_dark_title_bar(root)
        assistant.start()
        window.refresh()
        print(f"NEON v{__version__}: the window is open. Close it (or press Ctrl+C here) to quit.")
        if on_open is not None:
            on_open(window)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - one line, not a traceback
        log.error("The window stopped", exc_info=True)
        if debug:
            raise
        print(f"The window stopped because of an error: {exc}", file=sys.stderr)
        return 1
    finally:
        assistant.shutdown()
        if window is not None:
            window.close()
        else:
            try:
                root.destroy()
            except tk.TclError:
                pass
    return 0


def _no_window_message(exc: BaseException) -> str:
    detail = " ".join((str(exc).strip() or type(exc).__name__).split())
    lowered = detail.lower()
    if "display" in lowered:
        fix = "The window needs a desktop session; in a terminal without one, use: python cli.py"
    elif ".tcl" in lowered or "tcl_library" in lowered:
        fix = (
            "Parts of tkinter are missing from this Python: run the Python installer again and "
            "choose Repair, or Modify and tick 'tcl/tk and IDLE'."
        )
    else:
        fix = "To chat in the terminal instead, use: python cli.py"
    return f"Could not open the window ({detail}). {fix}"


def _use_sharp_text_on_windows() -> None:
    """Tell Windows that Neon handles display scaling itself, so text is not blurred."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - cosmetic; never stop the window over it
        log.debug("Could not turn on sharp text", exc_info=True)


def _use_dark_title_bar(root: object) -> None:
    """A dark title bar on Windows 10 and 11, to match the window."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        # Hidden while the title bar changes colour, so it is drawn dark from the start.
        root.withdraw()  # type: ignore[attr-defined]
        root.update()  # type: ignore[attr-defined]
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())  # type: ignore[attr-defined]
        value = ctypes.c_int(1)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (newer, then older Windows 10)
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined]
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                break
    except Exception:  # noqa: BLE001 - cosmetic only
        log.debug("Could not use a dark title bar", exc_info=True)
    finally:
        try:
            root.deiconify()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.debug("Could not show the window", exc_info=True)
