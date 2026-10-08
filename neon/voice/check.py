"""``python cli.py --voice-check``: test the microphone, speech recognition and the voice.

It also checks that Ollama is running and has the language model downloaded.
Every check prints one line starting with PASS, FAIL or SKIP; each FAIL comes
with a plain-English fix. The exit code is 0 only when nothing failed.
"""

from __future__ import annotations

import importlib.metadata
import math
import sys
import time
from typing import Callable

from neon.config import Settings, VoiceSettings
from neon.llm import LLMProvider, Notice, create_provider
from neon.voice.audio import ListenSettings, Recording, record, speech_thresholds
from neon.voice.errors import VoiceDependencyError, VoiceError, require
from neon.voice.microphone import SoundDeviceMicrophone, list_microphones
from neon.voice.stt import FasterWhisperSTT
from neon.voice.tts import create_tts

Write = Callable[[str], None]

CHECK_PHRASE = "NEON voice check"
CHECK_RECORD_SECONDS = 3.0
VOICE_PACKAGES = (("faster_whisper", "faster-whisper"), ("sounddevice", "sounddevice"), ("numpy", "numpy"))
_INDENT = "      "
_PRIVACY_FIX = (
    "Windows may be blocking the microphone: open Settings > Privacy & security > Microphone and "
    "turn on 'Microphone access' and 'Let desktop apps access your microphone'. Also check that "
    "the microphone is not muted (some laptops have a mute key)."
)


def voice_package_versions() -> list[str]:
    """Import the optional voice packages and report their versions."""
    found = []
    for module, distribution in VOICE_PACKAGES:
        require(module)
        try:
            version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            version = "?"
        found.append(f"{distribution} {version}")
    return found


def suggest_threshold(background: float, loudest: float) -> float | None:
    """A speech threshold between the background noise and the voice, if they differ enough."""
    floor = max(background, 0.0005)
    if loudest <= floor * 2:
        return None
    return float(f"{math.sqrt(floor * loudest):.2g}")


class _Report:
    def __init__(self, write: Write) -> None:
        self.write = write
        self.failed = 0

    def passed(self, text: str, *details: str) -> None:
        self.write(f"PASS  {text}")
        for detail in details:
            self.write(f"{_INDENT}{detail}")

    def fail(self, text: str, fix: str) -> None:
        self.failed += 1
        self.write(f"FAIL  {text}")
        self.write(f"{_INDENT}Fix: {fix}")

    def skip(self, text: str, reason: str) -> None:
        self.write(f"SKIP  {text} ({reason})")


def run_voice_check(
    settings: Settings,
    *,
    write: Write = print,
    record_seconds: float = CHECK_RECORD_SECONDS,
    make_provider: Callable[[Settings], LLMProvider] | None = None,
) -> int:
    """Run every voice check (and the language-model check), print the results, and return the exit code."""
    voice = settings.voice
    report = _Report(write)
    write("NEON voice check")
    mic_setting = voice.mic_device if voice.mic_device not in (None, "") else "system default"
    write(
        f"Settings: speech model {voice.stt_model}, microphone {mic_setting}, "
        f"speech threshold at most {voice.speech_threshold:g}"
    )

    # 1. The optional packages.
    try:
        versions = voice_package_versions()
    except VoiceDependencyError as exc:
        packages_ok = False
        report.fail("Voice packages are not ready", str(exc))
    else:
        packages_ok = True
        report.passed("Voice packages: " + ", ".join(versions))

    # 2. Microphones.
    microphones_ok = False
    if not packages_ok:
        report.skip("Microphones", "needs the voice packages")
    else:
        try:
            found = list_microphones()
        except VoiceError as exc:
            report.fail("Could not list the microphones", str(exc))
        else:
            if found:
                microphones_ok = True
                lines = [
                    f"{mic.index}: {mic.name}{' (default)' if mic.is_default else ''}" for mic in found
                ]
                lines.append("To use another one, set NEON_MIC_DEVICE in .env to its number or part of its name.")
                report.passed(f"Microphones: {len(found)} found", *lines)
            else:
                report.fail(
                    "Microphones: none found",
                    "Plug in a microphone or headset (or turn it on in Windows Settings > System > "
                    "Sound > Input), then run this check again.",
                )

    # 3. Speaking.
    tts = create_tts(voice)
    if voice.tts == "off":
        report.skip("Speaker", "speech output is turned off with NEON_TTS=off")
    elif not tts.available:
        report.fail("Speaker: no offline voice was found, so replies are only printed", _no_voice_fix())
    else:
        try:
            tts.speak(CHECK_PHRASE)
        except VoiceError as exc:
            report.fail(f"Speaker: could not say \"{CHECK_PHRASE}\"", str(exc))
        else:
            details = [
                "If you heard nothing, turn up the volume and check the output device "
                "(Windows Settings > System > Sound > Output)."
            ]
            voices = tts.voices()
            if voices:
                details.append(f"Voices: {', '.join(voices)} (choose one with NEON_TTS_VOICE in .env)")
            report.passed(f"Speaker: said \"{CHECK_PHRASE}\" with {tts.describe()}", *details)

    # 4. The speech model.
    stt = None
    if not packages_ok:
        report.skip("Speech model", "needs the voice packages")
    else:
        try:
            candidate = FasterWhisperSTT(
                voice.stt_model, language=voice.stt_language, models_dir=settings.models_dir
            )
            started = time.monotonic()
            candidate.load(notify=lambda message: write(f"{_INDENT}{message}"))
        except VoiceError as exc:
            report.fail(f"Speech model {voice.stt_model} could not be loaded", str(exc))
        else:
            stt = candidate
            report.passed(f"Speech model: {voice.stt_model} loaded in {time.monotonic() - started:.1f} s")

    # 5. Recording.
    recording: Recording | None = None
    if not microphones_ok:
        report.skip("Recording", "needs a microphone")
    else:
        try:
            microphone = SoundDeviceMicrophone(voice.mic_device)
            write(
                f"{_INDENT}Recording {record_seconds:g} seconds from {microphone.describe()}: "
                "say \"testing one two three\" now..."
            )
            with microphone.open() as stream:
                recording = record(stream, stream.sample_rate, record_seconds)
        except VoiceError as exc:
            report.fail("Recording failed", str(exc))
        else:
            _check_levels(report, recording, voice)

    # 6. Recognizing the recording.
    if stt is None or recording is None:
        report.skip("Speech recognition", "needs the speech model and a recording")
    elif recording.peak_level == 0.0:
        report.skip("Speech recognition", "the recording was silent")
    else:
        try:
            heard = stt.transcribe(recording.pcm, recording.sample_rate)
        except VoiceError as exc:
            report.fail("Speech recognition failed", str(exc))
        else:
            if heard:
                report.passed(f"Heard: \"{heard}\"")
            else:
                report.fail(
                    "Heard no words",
                    "Speak clearly while it records, close to the microphone. If the microphone "
                    "level above passed, try a larger model with NEON_STT_MODEL=small.en in .env.",
                )

    # 7. The language model (Ollama).
    check_language_model(report, settings, make_provider or create_provider)

    if report.failed:
        plural = "check" if report.failed == 1 else "checks"
        write(f"{report.failed} {plural} failed. Fix the FAIL lines above, then run: python cli.py --voice-check")
        return 1
    write("All checks passed. Start voice mode with: python cli.py --voice")
    return 0


def check_language_model(
    report: _Report, settings: Settings, make_provider: Callable[[Settings], LLMProvider]
) -> None:
    """Is Ollama running, and is the model downloaded? Says the exact ``ollama pull`` command if not."""
    if settings.provider == "mock":
        report.skip("Language model", "NEON_PROVIDER=mock uses the offline mock provider")
        return
    try:
        provider = make_provider(settings)
    except Exception as exc:  # noqa: BLE001 - a bad setting: say it, don't crash the check
        report.fail(f"Language model: Neon could not start it ({exc})", "Check NEON_MODEL and OLLAMA_HOST in .env.")
        return
    try:
        check_model = getattr(provider, "check_model", None)
        if callable(check_model):
            found = check_model()
            if found.ok:
                tip = getattr(provider, "model_size_tip", None)
                advice = tip() if callable(tip) else None
                report.passed(
                    f"Language model: {provider.model} is downloaded and Ollama is running",
                    *([f"Tip: {advice}"] if advice else []),
                )
            elif found.fallback:
                configured = getattr(provider, "configured_model", settings.model)
                report.fail(
                    f"Language model: {configured} isn't downloaded yet (until then Neon uses {found.fallback})",
                    f"Run: ollama pull {configured}",
                )
            else:
                report.fail(f"Language model: {found.problem}", found.fix)
            return
        warnings = provider.health_check()
        problems = [warning for warning in warnings if not isinstance(warning, Notice)]
        if problems:
            report.fail(f"Language model: {problems[0]}", "See the message above.")
        else:
            report.passed(f"Language model: {provider.describe()} is ready", *warnings)
    finally:
        provider.close()


def _check_levels(report: _Report, recording: Recording, voice: VoiceSettings) -> None:
    loudest = recording.peak_level
    background = recording.background_level
    seconds = f"{recording.duration:.1f}"
    if loudest == 0.0:
        report.fail(f"Microphone level: {seconds} s of pure silence (all zeros)", _PRIVACY_FIX)
        return
    # The same threshold voice mode would use here: a little above the background noise.
    threshold, _ = speech_thresholds(background, ListenSettings.from_voice_settings(voice))
    suggestion = suggest_threshold(background, loudest)
    measured = f"loudest {loudest:.2g}, background {background:.2g}, speech threshold {threshold:.2g}"
    if loudest < threshold:
        fix = (
            "Speak louder or closer to the microphone, or raise its volume in Windows Settings > "
            "System > Sound > Input."
        )
        if suggestion is not None and suggestion < threshold:
            fix += f" Or set NEON_SPEECH_THRESHOLD={suggestion:g} in .env."
        report.fail(f"Microphone level: your voice was too quiet ({measured})", fix)
    elif background >= threshold:
        if suggestion is not None and suggestion > threshold:
            fix = (
                f"Set NEON_SPEECH_THRESHOLD={suggestion:g} in .env (between the noise and your voice), "
                "or reduce the background noise."
            )
        else:
            fix = "Reduce the background noise or use a headset microphone; the noise is as loud as your voice."
        report.fail(
            f"Microphone level: background noise is above the speech threshold, so Neon would not "
            f"notice when you stop talking ({measured})",
            fix,
        )
    else:
        report.passed(f"Microphone level: {seconds} s recorded ({measured})")


def _no_voice_fix() -> str:
    if sys.platform == "win32":
        return (
            "Neon speaks with Windows PowerShell (powershell.exe), which is part of Windows. "
            "Check that it opens from the Start menu."
        )
    return "Install espeak-ng (for example: sudo apt install espeak-ng), then run this check again."
