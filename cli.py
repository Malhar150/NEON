#!/usr/bin/env python3
"""Chat with NEON in the terminal, by typing or by voice, or in a window.

    python cli.py                    # use the settings in .env
    python cli.py --provider mock    # try Neon without Ollama
    python cli.py --voice            # press Enter, speak, and hear the reply
    python cli.py --voice-check      # test the microphone, speech model and voice
    python cli.py --gui              # open the NEON window
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):  # pragma: no cover - checked before anything else is imported
    sys.exit("NEON needs Python 3.11 or newer (this is Python %d.%d)." % sys.version_info[:2])

import argparse
import json
import logging
import threading
from pathlib import Path
from typing import Callable

from neon import __version__
from neon.config import PROVIDERS, ConfigError, Settings, load_settings
from neon.core import Agent, SkillCallRecord, build_agent
from neon.core.confirm import parse_yes_no
from neon.gui.app import run_gui
from neon.llm import Notice, create_provider
from neon.logs import configure_console, current_log_file, details_hint, log_file
from neon.reminders import Reminder, ReminderScheduler, book_for
from neon.voice import VoiceDependencyError, VoiceError, VoiceSession, create_voice_session
from neon.voice.check import run_voice_check

PROJECT_ROOT = Path(__file__).resolve().parent
PROMPT = "You> "
REPLY_PREFIX = "Neon> "
COMMANDS = (
    ("/help", "Show this help"),
    ("/reset", "Forget the conversation so far (your notes are kept)"),
    ("/exit", "Quit Neon (also /quit, Ctrl+C or Ctrl+D)"),
)
VOICE_HINT = "Press Enter and speak (Neon stops listening when you pause), or type a message."
CONFIRM_PROMPT = "Yes or no? "
CONFIRM_PROMPT_VOICE = "Yes or no? (type it, or press Enter and say it) "
NOT_UNDERSTOOD = "  Please answer yes or no."
#: How many unclear answers before a question counts as a no.
CONFIRM_ATTEMPTS = 3
REMINDERS_NOTE = "Reminders, timers and alarms only go off while Neon is open."

log = logging.getLogger("neon.cli")
#: One reply is spoken at a time (a reminder can go off while Neon is speaking).
_speaking = threading.Lock()
#: Set while the chat waits at the "You> " prompt, so a reminder can show the prompt again.
_at_prompt = threading.Event()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _configure_console()
    configure_console(args.debug)

    try:
        settings = load_settings(
            args.env_file,
            overrides={"NEON_PROVIDER": args.provider, "NEON_MODEL": args.model},
        )
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        print("Check your .env file (see .env.example).", file=sys.stderr)
        return 2

    # Every problem is also written, with all its details, to data/neon.log.
    with log_file(settings.data_dir, debug=args.debug):
        return _run(args, settings)


def _run(args: argparse.Namespace, settings: Settings) -> int:
    log.info(
        "Mode: %s | provider %s, model %s",
        "voice check" if args.voice_check else "window" if args.gui else "voice" if args.voice else "text",
        settings.provider,
        settings.model,
    )
    if args.voice_check:
        try:
            return run_voice_check(settings)
        except KeyboardInterrupt:
            print("")
            print("Voice check cancelled.")
            return 1

    if args.gui:
        return run_gui(settings, debug=args.debug)

    voice: VoiceSession | None = None
    if args.voice:
        try:
            voice = create_voice_session(settings)
        except Exception as exc:  # noqa: BLE001 - a missing extra or a bad microphone setting
            log.warning("Voice mode could not start", exc_info=True)
            if args.debug and not isinstance(exc, VoiceError):
                raise
            print(_voice_start_failure(exc), file=sys.stderr)
            return 1

    try:
        agent = build_agent(settings, provider=create_provider(settings), voice=voice is not None)
    except Exception as exc:  # noqa: BLE001 - show a message, not a traceback
        log.error("Neon could not start", exc_info=True)
        if args.debug:
            raise
        print(f"Could not start Neon: {exc}", file=sys.stderr)
        return 1

    scheduler: ReminderScheduler | None = None
    try:
        print(f"NEON v{__version__} ({'voice' if voice is not None else 'text'} mode)")
        warnings = agent.provider.health_check()  # may switch to the fallback model
        print(f"Model: {agent.provider.describe()} | Data folder: {settings.data_dir}")
        if settings.provider == "mock":
            print("Using the offline mock provider: replies are simple rule-based answers.")
        for warning in warnings:
            print(f"{'Note' if isinstance(warning, Notice) else 'Warning'}: {warning}")
        if voice is not None:
            print(voice.describe())
            try:
                voice.start(print)
            except KeyboardInterrupt:
                print("")
                print("Goodbye.")
                return 0
            except Exception as exc:  # noqa: BLE001 - e.g. the model download failed
                log.warning("The speech model could not be loaded", exc_info=True)
                if args.debug and not isinstance(exc, VoiceError):
                    raise
                print(_voice_start_failure(exc), file=sys.stderr)
                return 1
            print(VOICE_HINT)
        print("Type /help for commands, /exit to quit.")
        scheduler = ReminderScheduler(book_for(settings.data_dir), reminder_alert(print, voice))
        scheduler.start()
        return run_repl(agent, voice=voice)
    finally:
        if scheduler is not None:
            scheduler.stop()
        agent.provider.close()


def reminder_alert(
    write: Callable[[str], None],
    voice: VoiceSession | None,
    *,
    show_prompt: Callable[[], None] | None = None,
) -> Callable[[str, Reminder], None]:
    """What the terminal does when a reminder goes off (on the scheduler's thread): print it, and say it."""

    def alert(message: str, reminder: Reminder) -> None:
        waiting = _at_prompt.is_set()
        write(f"\n{REPLY_PREFIX}{message}" if waiting else f"{REPLY_PREFIX}{message}")
        if waiting:  # show the prompt again, so it is clear that typing still works
            (show_prompt or _show_prompt)()
        if voice is not None:
            _reply_voice(message, write, voice)

    return alert


def _show_prompt() -> None:
    sys.stdout.write(PROMPT)
    sys.stdout.flush()


def run_repl(
    agent: Agent,
    *,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
    voice: VoiceSession | None = None,
) -> int:
    """The read-eval-print loop. Returns the process exit code.

    With ``voice``, an empty line starts listening (push-to-talk) and every
    reply is also spoken. Typed messages work the same in both modes.

    Skills that change something big (closing an app, shutting down) ask a
    yes/no question here first; see :class:`Confirmation`.
    """
    confirm = Confirmation(read, write, voice)
    agent.skills.context.ask = confirm
    while True:
        try:
            _at_prompt.set()
            line = read(PROMPT)
        except (EOFError, KeyboardInterrupt):
            write("")
            write("Goodbye.")
            return 0
        finally:
            _at_prompt.clear()
        text = line.strip()
        confirm.spoken = False
        if not text:
            if voice is None:
                continue
            heard = _listen(voice, write)
            if not heard:
                continue
            text = heard
            confirm.spoken = True
        elif text.startswith("/"):
            command = text.split()[0].lower()
            if command in ("/exit", "/quit"):
                write("Goodbye.")
                return 0
            if command == "/help":
                write(help_text(agent, voice=voice is not None))
            elif command == "/reset":
                agent.reset()
                write("Conversation history cleared. Your notes are kept.")
            else:
                write(f"Unknown command {command}. Type /help to see the commands.")
            continue

        try:
            result = agent.chat(text)
        except KeyboardInterrupt:
            write("(interrupted)")
            continue
        except Exception as exc:  # noqa: BLE001 - keep the chat alive
            log.error("The turn failed", exc_info=True)
            _reply(_with_details(f"Sorry, something went wrong: {exc}"), write, voice)
            continue
        for call in result.skill_calls:
            write(format_skill_call(call))
        _reply(result.reply, write, voice)


class Confirmation:
    """Asks a skill's yes/no question in the terminal ("Close Notepad?").

    In voice mode the question is spoken too, and when the request itself was
    spoken Neon listens for the answer straight away. Typing works in every
    mode (an empty line listens again in voice mode). Anything but a clear yes,
    including Ctrl+C and the end of input, counts as a no.
    """

    def __init__(
        self,
        read: Callable[[str], str],
        write: Callable[[str], None],
        voice: VoiceSession | None = None,
    ) -> None:
        self.read = read
        self.write = write
        self.voice = voice
        #: The current request was spoken, so the answer is listened for first.
        self.spoken = False

    def __call__(self, question: str) -> bool:
        voice, write = self.voice, self.write
        _reply(question, write, voice)
        if voice is not None and self.spoken:
            answer = parse_yes_no(_listen(voice, write))
            if answer is not None:
                return answer
        for _ in range(CONFIRM_ATTEMPTS):
            try:
                line = self.read(CONFIRM_PROMPT_VOICE if voice is not None else CONFIRM_PROMPT)
            except (EOFError, KeyboardInterrupt):
                write("")
                return False
            text = line.strip()
            if not text and voice is not None:
                text = _listen(voice, write) or ""
            answer = parse_yes_no(text)
            if answer is not None:
                return answer
            write(NOT_UNDERSTOOD)
        return False


def _listen(voice: VoiceSession, write: Callable[[str], None]) -> str | None:
    """One push-to-talk turn. Never raises (except to quit), so the chat stays alive."""
    try:
        return voice.listen(write)
    except KeyboardInterrupt:
        write("  (stopped listening)")
    except Exception as exc:  # noqa: BLE001 - keep the chat alive
        log.error("Listening failed", exc_info=True)
        write(_with_details(f"  Sorry, voice input failed: {exc}"))
    return None


def _reply(text: str, write: Callable[[str], None], voice: VoiceSession | None) -> None:
    write(f"{REPLY_PREFIX}{text}")
    if voice is not None:
        _reply_voice(text, write, voice)


def _reply_voice(text: str, write: Callable[[str], None], voice: VoiceSession) -> None:
    try:
        with _speaking:
            voice.speak(text, write)
    except KeyboardInterrupt:
        write("  (stopped speaking)")
    except Exception as exc:  # noqa: BLE001 - keep the chat alive
        log.error("Speaking failed", exc_info=True)
        write(_with_details(f"  Sorry, speaking failed: {exc}"))


def _voice_start_failure(exc: BaseException) -> str:
    if isinstance(exc, VoiceDependencyError):
        return str(exc)  # already one complete line with the fix (the install command)
    return _with_details(f"Could not start voice mode: {exc}")


def _with_details(message: str) -> str:
    """Point to the log file, where the full details of a problem are."""
    hint = details_hint(current_log_file())
    return f"{message} {hint}" if hint else message


def help_text(agent: Agent, *, voice: bool = False) -> str:
    lines = ["Commands:"]
    lines += [f"  {name:<8}{description}" for name, description in COMMANDS]
    if voice:
        lines.append(f"  {'Enter':<8}Talk: press Enter on an empty line, then speak")
    lines.append("")
    lines.append("Skills Neon can use:")
    skills = list(agent.skills)
    if not skills:
        lines.append("  (none)")
    width = max((len(found.name) for found in skills), default=0) + 2
    for found in skills:
        summary = found.description.split(". ")[0].rstrip(".")
        lines.append(f"  {found.name:<{width}}{summary}.")
    lines.append("")
    lines.append("Anything else you type is sent to Neon.")
    lines.append(REMINDERS_NOTE)
    return "\n".join(lines)


def format_skill_call(call: SkillCallRecord) -> str:
    if isinstance(call.arguments, dict):
        arguments = json.dumps(call.arguments, ensure_ascii=False)
    else:
        arguments = repr(call.arguments)
    status = "" if call.result.ok else "  (failed)"
    return f"  [skill] {call.name} {arguments}{status}"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chat with NEON in the terminal.")
    parser.add_argument(
        "--provider", choices=PROVIDERS, help="override NEON_PROVIDER for this run"
    )
    parser.add_argument("--model", help="override NEON_MODEL for this run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--voice",
        action="store_true",
        help="talk to Neon: press Enter, speak, and hear the reply (needs the voice extra)",
    )
    mode.add_argument(
        "--voice-check",
        action="store_true",
        help="test the microphone, speech recognition and speech output, then exit",
    )
    mode.add_argument(
        "--gui",
        action="store_true",
        help="open the NEON window: chat by typing or push-to-talk (F2 or Ctrl+Space)",
    )
    parser.add_argument(
        "--env-file",
        default=str(PROJECT_ROOT / ".env"),
        help="path to the .env file (default: .env next to cli.py)",
    )
    parser.add_argument("--debug", action="store_true", help="show debug logs and tracebacks")
    parser.add_argument("--version", action="version", version=f"NEON {__version__}")
    return parser.parse_args(argv)


def _configure_console() -> None:
    # Never crash on characters the console encoding cannot show (e.g. on a
    # Windows code page when output is redirected); print a replacement instead.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass


if __name__ == "__main__":
    sys.exit(main())
