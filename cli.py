#!/usr/bin/env python3
"""Chat with NEON in the terminal.

    python cli.py                    # use the settings in .env
    python cli.py --provider mock    # try Neon without Ollama
    python cli.py --provider claude  # use Claude as the brain (needs ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):  # pragma: no cover - checked before anything else is imported
    sys.exit("NEON needs Python 3.11 or newer (this is Python %d.%d)." % sys.version_info[:2])

import argparse
import json
import logging
from pathlib import Path
from typing import Callable

from neon import __version__
from neon.confirm import is_yes
from neon.config import PROVIDERS, ConfigError, load_settings
from neon.core import Agent, SkillCallRecord, build_agent
from neon.llm import create_provider

PROJECT_ROOT = Path(__file__).resolve().parent
PROMPT = "You> "
REPLY_PREFIX = "Neon> "
COMMANDS = (
    ("/help", "Show this help"),
    ("/reset", "Forget the conversation so far (your notes are kept)"),
    ("/exit", "Quit Neon (also /quit, Ctrl+C or Ctrl+D)"),
)

log = logging.getLogger("neon.cli")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _configure_console()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    try:
        settings = load_settings(
            args.env_file,
            overrides={
                "NEON_PROVIDER": args.provider,
                "NEON_MODEL": args.model,
                "CLAUDE_MODEL": args.model,
            },
        )
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        print("Check your .env file (see .env.example).", file=sys.stderr)
        return 2

    try:
        agent = build_agent(
            settings, provider=create_provider(settings), confirm=terminal_confirm
        )
    except Exception as exc:  # noqa: BLE001 - show a message, not a traceback
        if args.debug:
            raise
        print(f"Could not start Neon: {exc}", file=sys.stderr)
        return 1

    try:
        print(f"NEON v{__version__} (text mode)")
        print(f"Model: {agent.provider.describe()} | Data folder: {settings.data_dir}")
        if settings.provider == "mock":
            print("Using the offline mock provider: replies are simple rule-based answers.")
        for warning in agent.provider.health_check():
            print(f"Warning: {warning}")
        print("Type /help for commands, /exit to quit.")
        return run_repl(agent)
    finally:
        agent.provider.close()


def run_repl(
    agent: Agent,
    *,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
) -> int:
    """The read-eval-print loop. Returns the process exit code."""
    while True:
        try:
            line = read(PROMPT)
        except (EOFError, KeyboardInterrupt):
            write("")
            write("Goodbye.")
            return 0
        text = line.strip()
        if not text:
            continue

        if text.startswith("/"):
            command = text.split()[0].lower()
            if command in ("/exit", "/quit"):
                write("Goodbye.")
                return 0
            if command == "/help":
                write(help_text(agent))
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
            log.debug("The turn failed", exc_info=True)
            write(f"{REPLY_PREFIX}Sorry, something went wrong: {exc}")
            continue
        for call in result.skill_calls:
            write(format_skill_call(call))
        write(f"{REPLY_PREFIX}{result.reply}")


def terminal_confirm(
    question: str,
    *,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
) -> bool:
    """Ask a yes/no question in the terminal. Anything but a clear yes is a no."""
    try:
        answer = read(f"  [confirm] {question} [y/N] ")
    except (EOFError, KeyboardInterrupt):
        write("")
        return False
    return is_yes(answer)


def help_text(agent: Agent) -> str:
    lines = ["Commands:"]
    lines += [f"  {name:<8}{description}" for name, description in COMMANDS]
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
