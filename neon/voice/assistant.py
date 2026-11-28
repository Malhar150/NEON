"""The voice conversation loop. Hardware-free: devices are passed in."""

from __future__ import annotations

import logging
import re
from typing import Callable

from neon.confirm import is_yes
from neon.core.agent import Agent
from neon.voice.devices import Recorder, Speaker, Transcriber, Waiter
from neon.voice.speech_text import clean_for_speech

log = logging.getLogger(__name__)

STOP_PHRASES = (
    "goodbye neon", "bye neon", "stop listening", "go to sleep neon", "exit neon", "shut up neon",
)
# Whisper sometimes "hears" these in silence or noise.
_NOISE_TRANSCRIPTS = {"", "you", "thank you", "thanks for watching", "bye", ".", "uh", "um"}


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9' ]+", "", text.lower()).strip()


class VoiceAssistant:
    """wake -> listen -> transcribe -> agent -> speak, with follow-ups and confirmations."""

    def __init__(
        self,
        agent: Agent,
        waiter: Waiter,
        recorder: Recorder,
        transcriber: Transcriber,
        speaker: Speaker,
        *,
        follow_up_seconds: float = 4.0,
        write: Callable[[str], None] = print,
    ) -> None:
        self.agent = agent
        self.waiter = waiter
        self.recorder = recorder
        self.transcriber = transcriber
        self.speaker = speaker
        self.follow_up_seconds = follow_up_seconds
        self.write = write
        # Risky skills (shutdown...) now ask by voice.
        agent.skills.confirm = self.confirm

    # -- the loop -------------------------------------------------------------

    def run(self) -> None:
        self.say("Neon online.")
        while self.waiter.wait():
            self.write("  (listening...)")
            if not self.converse(start_timeout=6.0):
                break
        self.say("Goodbye.")

    def converse(self, start_timeout: float) -> bool:
        """Handle one request plus any follow-ups. False means the user said stop."""
        timeout = start_timeout
        while True:
            heard = self.listen(timeout)
            if heard is None:
                return True  # silence: go back to waiting for the wake word
            if any(phrase in _normalize(heard) for phrase in STOP_PHRASES):
                return False
            self.answer(heard)
            if self.follow_up_seconds <= 0:
                return True
            timeout = self.follow_up_seconds

    def listen(self, timeout: float) -> str | None:
        audio = self.recorder.record(start_timeout=timeout)
        if audio.size == 0:
            return None
        text = self.transcriber.transcribe(audio).strip()
        if _normalize(text) in _NOISE_TRANSCRIPTS:
            return None
        self.write(f"You> {text}")
        return text

    def answer(self, text: str) -> None:
        try:
            result = self.agent.chat(text)
        except Exception as exc:  # noqa: BLE001 - keep listening
            log.debug("The turn failed", exc_info=True)
            self.say(f"Sorry, something went wrong: {exc}")
            return
        for call in result.skill_calls:
            status = "" if call.result.ok else "  (failed)"
            self.write(f"  [skill] {call.name} {call.arguments}{status}")
        self.write(f"Neon> {result.reply}")
        self.speak(result.reply)

    # -- confirmations ----------------------------------------------------------

    def confirm(self, question: str) -> bool:
        self.write(f"  [confirm] {question}")
        self.speak(f"{question} Say yes or no.")
        reply = self.listen(timeout=6.0)
        agreed = is_yes(reply or "")
        self.write(f"  [confirm] {'yes' if agreed else 'no'}")
        return agreed

    # -- output -----------------------------------------------------------------

    def say(self, text: str) -> None:
        self.write(f"Neon> {text}")
        self.speak(text)

    def speak(self, text: str) -> None:
        try:
            self.speaker.speak(clean_for_speech(text))
        except Exception as exc:  # noqa: BLE001 - text on screen is enough
            log.warning("Could not speak: %s", exc)
