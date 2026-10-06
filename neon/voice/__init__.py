"""Voice input and output: push-to-talk recording, speech-to-text and text-to-speech.

The speech-recognition and microphone packages (faster-whisper, sounddevice,
numpy) are an optional extra, ``pip install -e ".[voice]"``. They are imported
only when voice is used, so the text-only install stays light, and a missing
package becomes a :class:`VoiceDependencyError` with the install command.
"""

from neon.config import Settings
from neon.voice.audio import AudioStream, ListenSettings, Microphone, Recording, level, listen, record
from neon.voice.errors import (
    INSTALL_COMMAND,
    MISSING_EXTRA_MESSAGE,
    VoiceDependencyError,
    VoiceError,
    require,
)
from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS
from neon.voice.session import VoiceSession
from neon.voice.stt import FasterWhisperSTT, SpeechToText
from neon.voice.tts import SilentSpeech, TextToSpeech, create_tts, speakable_text

__all__ = [
    "INSTALL_COMMAND",
    "MISSING_EXTRA_MESSAGE",
    "AudioStream",
    "FakeMicrophone",
    "FasterWhisperSTT",
    "ListenSettings",
    "Microphone",
    "MockSTT",
    "MockTTS",
    "Recording",
    "SilentSpeech",
    "SpeechToText",
    "TextToSpeech",
    "VoiceDependencyError",
    "VoiceError",
    "VoiceSession",
    "create_tts",
    "create_voice_session",
    "level",
    "listen",
    "record",
    "require",
    "speakable_text",
]


def create_voice_session(settings: Settings) -> VoiceSession:
    """Build the real voice setup from settings.

    Raises :class:`VoiceDependencyError` when the voice extra is missing, and
    :class:`VoiceError` for other problems (for example an unknown microphone).
    The speech model is loaded later, by :meth:`VoiceSession.start`.
    """
    from neon.voice.microphone import SoundDeviceMicrophone

    voice = settings.voice
    stt = FasterWhisperSTT(voice.stt_model, language=voice.stt_language, models_dir=settings.models_dir)
    microphone = SoundDeviceMicrophone(voice.mic_device)
    return VoiceSession(microphone, stt, create_tts(voice), ListenSettings.from_voice_settings(voice))
