"""Push-to-talk: record a spoken request, transcribe it, and speak replies."""

from __future__ import annotations

import logging
import time
from typing import Callable

from neon.voice.audio import STOP_MAX_LENGTH, ListenSettings, Microphone, listen
from neon.voice.errors import VoiceError
from neon.voice.stt import SpeechToText
from neon.voice.tts import TextToSpeech, speakable_text

log = logging.getLogger(__name__)

Write = Callable[[str], None]

LISTENING = "  Listening... speak now (Neon stops when you pause; Ctrl+C cancels)"
HEARD_PREFIX = "  Heard: "
NOTHING_HEARD = "  I didn't hear anything. Press Enter and speak, or type your message."
NO_WORDS = "  Sorry, I couldn't make out any words. Press Enter to try again, or type your message."
SILENT_MICROPHONE = (
    "  The microphone sent only silence. Windows may be blocking it: open Settings > Privacy & "
    "security > Microphone and turn on 'Microphone access' and 'Let desktop apps access your "
    "microphone'. Also check that the microphone is not muted."
)


class VoiceSession:
    """The voice side of a conversation: a microphone, a recognizer and a voice."""

    def __init__(
        self,
        microphone: Microphone,
        stt: SpeechToText,
        tts: TextToSpeech,
        settings: ListenSettings | None = None,
    ) -> None:
        self.microphone = microphone
        self.stt = stt
        self.tts = tts
        self.settings = settings if settings is not None else ListenSettings()
        #: Turned off for the rest of the session if speaking fails.
        self.speaking = tts.available

    def start(self, write: Write) -> None:
        """Load the speech model (downloading it the first time). Raises :class:`VoiceError`."""
        write(f"Loading the speech model {self.stt.model}...")
        started = time.monotonic()
        self.stt.load(notify=write)
        log.debug("Speech model ready in %.1f s", time.monotonic() - started)

    def describe(self) -> str:
        return (
            f"Speech recognition: {self.stt.describe()} | Voice: {self.tts.describe()} | "
            f"Microphone: {self.microphone.describe()}"
        )

    def listen(self, write: Write) -> str | None:
        """Record one spoken request and return its text, or None (after telling the user why)."""
        write(LISTENING)
        try:
            with self.microphone.open() as stream:
                recording = listen(stream, stream.sample_rate, self.settings)
        except VoiceError as exc:
            write(f"  {exc}")
            return None
        if recording.peak_level == 0.0 and recording.pcm:
            write(SILENT_MICROPHONE)
            return None
        if not recording.heard_speech:
            write(NOTHING_HEARD)
            return None
        if recording.stop_reason == STOP_MAX_LENGTH:
            write(
                f"  (Stopped listening at the {self.settings.max_seconds:g}-second limit. If Neon "
                "keeps listening after you stop talking, run: python cli.py --voice-check)"
            )
        try:
            text = self.stt.transcribe(recording.pcm, recording.sample_rate)
        except VoiceError as exc:
            write(f"  {exc}")
            return None
        text = text.strip()
        if not text:
            write(NO_WORDS)
            return None
        write(f"{HEARD_PREFIX}{text}")
        return text

    def speak(self, text: str, write: Write) -> None:
        """Say a reply aloud. A failure is reported once and speaking is turned off."""
        if not self.speaking:
            return
        spoken = speakable_text(text)
        if not spoken:
            return
        try:
            self.tts.speak(spoken)
        except VoiceError as exc:
            self.speaking = False
            write(f"  {exc} Replies will only be printed from now on.")
