"""Push-to-talk: record a spoken request, transcribe it, and speak replies."""

from __future__ import annotations

import logging
import time
from typing import Callable

from neon.logs import current_log_file, details_hint
from neon.voice.audio import STOP_END_OF_STREAM, STOP_MAX_LENGTH, ListenSettings, Microphone, Recording, listen
from neon.voice.errors import VoiceError
from neon.voice.stt import SpeechToText
from neon.voice.tts import TextToSpeech, speakable_text

log = logging.getLogger(__name__)

Write = Callable[[str], None]

#: Below this level the microphone is as good as silent (it is muted or blocked).
NEAR_SILENCE = 0.001

LISTENING = "  Listening... speak now (Neon stops when you pause; Ctrl+C cancels)"
HEARD_PREFIX = "  Heard: "
NOTHING_HEARD = (
    "  I didn't hear anything. Open Windows Settings > Privacy & security > Microphone, turn on "
    "'Let desktop apps access your microphone', and check the right mic is your default input."
)
TOO_QUIET = (
    "  I didn't hear you speak: the loudest sound was {loudest:.4f}, and speech needs about "
    "{needed:.4f}. Speak louder or closer to the microphone, or turn up its volume in Windows "
    "Settings > System > Sound > Input."
)
STOPPED_EARLY = "  (Stopped listening before you said anything.)"
NO_WORDS = "  Sorry, I couldn't make out any words. Press Enter to try again, or type your message."
SILENT_MICROPHONE = (
    "  The microphone sent only silence. Windows may be blocking it: open Settings > Privacy & "
    "security > Microphone and turn on 'Microphone access' and 'Let desktop apps access your "
    "microphone'. Also check that the microphone is not muted, and that the right mic is your "
    "default input."
)
#: The start of every message about a recording in which no speech was found.
NOT_HEARD_MESSAGES = (NOTHING_HEARD, TOO_QUIET.split("{")[0], SILENT_MICROPHONE)


class VoiceSession:
    """The voice side of a conversation: a microphone, a recognizer and a voice."""

    def __init__(
        self,
        microphone: Microphone,
        stt: SpeechToText,
        tts: TextToSpeech,
        settings: ListenSettings | None = None,
        *,
        on_threshold: Callable[[float], None] | None = None,
    ) -> None:
        self.microphone = microphone
        self.stt = stt
        self.tts = tts
        self.settings = settings if settings is not None else ListenSettings()
        #: Told the speech threshold while listening (it adapts to the background noise).
        self.on_threshold = on_threshold
        #: Turned off for the rest of the session if speaking fails.
        self.speaking = tts.available

    def start(self, write: Write) -> None:
        """Load the speech model (downloading it the first time). Raises :class:`VoiceError`."""
        write(f"Loading the speech model {self.stt.model}...")
        started = time.monotonic()
        self.stt.load(notify=write)
        log.info("Speech model %s ready in %.1f s", self.stt.model, time.monotonic() - started)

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
                recording = listen(stream, stream.sample_rate, self.settings, on_threshold=self.on_threshold)
        except VoiceError as exc:
            log.warning("The microphone failed: %s", exc, exc_info=True)
            write(f"  {exc}{_details()}")
            return None
        log.info(
            "Recorded %.1f s from %s: %s, loudest %.4f, background %.4f, speech threshold %.4f, stopped by %s",
            recording.duration,
            self.microphone.describe(),
            "speech" if recording.heard_speech else "no speech",
            recording.peak_level,
            recording.background_level,
            recording.threshold,
            recording.stop_reason,
        )
        if not recording.heard_speech:
            write(self._not_heard(recording))
            return None
        if recording.stop_reason == STOP_MAX_LENGTH:
            write(
                f"  (Stopped listening at the {self.settings.max_seconds:g}-second limit. If Neon "
                "keeps listening after you stop talking, run: python cli.py --voice-check)"
            )
        try:
            text = self.stt.transcribe(recording.pcm, recording.sample_rate)
        except VoiceError as exc:
            log.warning("Speech recognition failed: %s", exc, exc_info=True)
            write(f"  {exc}{_details()}")
            return None
        text = text.strip()
        if not text:
            log.info("Speech recognition found no words")
            write(NO_WORDS)
            return None
        write(f"{HEARD_PREFIX}{text}")
        return text

    def _not_heard(self, recording: Recording) -> str:
        """Why no speech was found, with the fix, the microphone used and the others."""
        if recording.stop_reason == STOP_END_OF_STREAM and recording.duration < 1.0:
            return STOPPED_EARLY  # the user ended it straight away (or the audio ran out)
        if recording.peak_level == 0.0:
            message = SILENT_MICROPHONE
        elif recording.peak_level < NEAR_SILENCE:
            message = NOTHING_HEARD
        else:
            message = TOO_QUIET.format(loudest=recording.peak_level, needed=recording.threshold)
        return f"{message}{self._which_microphone()}{_details()}"

    def _which_microphone(self) -> str:
        text = f" Neon listened to: {self.microphone.describe()}."
        try:
            others = self.microphone.others()
        except Exception:  # noqa: BLE001 - only makes the message more helpful
            log.debug("Could not list the other microphones", exc_info=True)
            others = ""
        if others:
            text += f" Other microphones: {others}. To use one, set NEON_MIC_DEVICE in .env to its number."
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
            log.warning("Speaking failed: %s", exc, exc_info=True)
            self.speaking = False
            write(f"  {exc} Replies will only be printed from now on.")


def _details() -> str:
    """A pointer to the log file, which has the full details (empty when there is none)."""
    hint = details_hint(current_log_file())
    return f" {hint}" if hint else ""
