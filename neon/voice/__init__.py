"""Voice mode: wake word -> microphone -> speech-to-text -> agent -> text-to-speech.

The heavy libraries (sounddevice, faster-whisper, openWakeWord, edge-tts) are
optional extras, imported only when voice mode starts:

    pip install -e ".[voice]"
"""

from neon.voice.assistant import VoiceAssistant
from neon.voice.endpoint import EndpointDetector
from neon.voice.settings import VoiceSettings, load_voice_settings
from neon.voice.speech_text import clean_for_speech

__all__ = [
    "EndpointDetector",
    "VoiceAssistant",
    "VoiceSettings",
    "clean_for_speech",
    "load_voice_settings",
]
