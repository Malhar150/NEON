#!/usr/bin/env python3
"""Talk to NEON out loud.

    python voice.py                  # say "Hey Jarvis", then your request
    python voice.py --push-to-talk   # press Enter instead of using the wake word
    python voice.py --list-mics      # show microphones, then use --mic NUMBER

Needs the voice extras:  python -m pip install -e ".[voice]"
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):  # pragma: no cover
    sys.exit("NEON needs Python 3.11 or newer (this is Python %d.%d)." % sys.version_info[:2])

import argparse
import logging
from pathlib import Path

from neon import __version__
from neon.config import PROVIDERS, ConfigError, load_settings
from neon.core import build_agent
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT, VOICE_PROMPT_ADDENDUM
from neon.llm import create_provider
from neon.voice.assistant import VoiceAssistant
from neon.voice.devices import (
    INSTALL_HINT,
    Microphone,
    PushToTalk,
    VoiceSetupError,
    WakeWord,
    WhisperTranscriber,
    make_speaker,
    missing_voice_packages,
)
from neon.voice.settings import load_voice_settings

PROJECT_ROOT = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass

    if args.list_mics:
        try:
            import sounddevice

            print(sounddevice.query_devices())
        except Exception as exc:  # noqa: BLE001
            print(f"Could not list microphones: {exc}\n{INSTALL_HINT}", file=sys.stderr)
            return 1
        return 0

    try:
        settings = load_settings(
            args.env_file,
            overrides={"NEON_PROVIDER": args.provider, "NEON_MODEL": args.model, "CLAUDE_MODEL": args.model},
        )
        voice = load_voice_settings(args.env_file)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    missing = missing_voice_packages(voice.tts_engine, wake_word=not args.push_to_talk)
    if missing:
        print(f"Voice mode needs: {', '.join(missing)}\n{INSTALL_HINT}", file=sys.stderr)
        return 2

    mic = int(args.mic) if args.mic and args.mic.isdigit() else args.mic
    try:
        print(f"NEON v{__version__} (voice mode)")
        print(f"Loading speech recognition ({voice.stt_model}); the first run downloads it...")
        transcriber = WhisperTranscriber(voice.stt_model, voice.stt_language)
        recorder = Microphone(min_threshold=voice.mic_threshold, device=mic)
        speaker = make_speaker(voice.tts_engine, voice.tts_voice)
        waiter = PushToTalk() if args.push_to_talk else _wake_word_or_push_to_talk(voice, mic)
    except VoiceSetupError as exc:
        print(f"Could not start voice mode: {exc}", file=sys.stderr)
        return 1

    try:
        agent = build_agent(
            settings,
            provider=create_provider(settings),
            system_prompt=DEFAULT_SYSTEM_PROMPT + VOICE_PROMPT_ADDENDUM,
        )
    except Exception as exc:  # noqa: BLE001
        if args.debug:
            raise
        print(f"Could not start Neon: {exc}", file=sys.stderr)
        return 1

    try:
        print(f"Brain: {agent.provider.describe()}")
        for warning in agent.provider.health_check():
            print(f"Warning: {warning}")
        if isinstance(waiter, WakeWord):
            print(f"Say '{voice.wake_word.replace('_', ' ')}' to talk. Say 'goodbye Neon' or press Ctrl+C to quit.")
        VoiceAssistant(
            agent, waiter, recorder, transcriber, speaker,
            follow_up_seconds=voice.follow_up_seconds,
        ).run()
    except KeyboardInterrupt:
        print("\nGoodbye.")
    finally:
        agent.provider.close()
    return 0


def _wake_word_or_push_to_talk(voice, mic):
    try:
        return WakeWord(voice.wake_word, voice.wake_threshold, device=mic)
    except VoiceSetupError as exc:
        print(f"Wake word unavailable ({exc}). Using push-to-talk instead.")
        return PushToTalk()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talk to NEON out loud.")
    parser.add_argument("--push-to-talk", action="store_true", help="press Enter to talk instead of the wake word")
    parser.add_argument("--mic", help="microphone number or name (see --list-mics)")
    parser.add_argument("--list-mics", action="store_true", help="list audio devices and exit")
    parser.add_argument("--provider", choices=PROVIDERS, help="override NEON_PROVIDER for this run")
    parser.add_argument("--model", help="override the model for this run")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="path to the .env file")
    parser.add_argument("--debug", action="store_true", help="show debug logs and tracebacks")
    parser.add_argument("--version", action="version", version=f"NEON {__version__}")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
