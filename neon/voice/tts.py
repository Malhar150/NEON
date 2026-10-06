"""Text-to-speech: the interface and the offline system voices.

* **Windows**: the built-in voices (``System.Speech``), driven through Windows
  PowerShell, so no extra package is needed.
* **macOS**: the ``say`` command.
* **Linux**: ``espeak-ng`` or ``espeak`` when installed.
* Anywhere else, or with ``NEON_TTS=off``: replies are printed only.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path

from neon.config import VoiceSettings
from neon.voice.errors import VoiceError

log = logging.getLogger(__name__)

MAX_SPOKEN_CHARS = 700
ON_SCREEN_NOTE = "The full answer is on screen."
_BASE_WORDS_PER_MINUTE = 175

# The text, voice and rate are passed in environment variables, never pasted
# into the script, so nothing in a reply can be run as PowerShell code.
_SPEAK_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $wanted = $env:NEON_TTS_VOICE
        if ($wanted) {
            $match = $null
            foreach ($installed in $synth.GetInstalledVoices()) {
                $name = $installed.VoiceInfo.Name
                if ($installed.Enabled -and $name.IndexOf($wanted, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                    $match = $name
                    break
                }
            }
            if ($match) {
                $synth.SelectVoice($match)
            } else {
                [Console]::Error.WriteLine('No Windows voice matches NEON_TTS_VOICE=' + $wanted + '; using the default voice.')
            }
        }
        $synth.Rate = [int]$env:NEON_TTS_RATE
        $synth.SetOutputToDefaultAudioDevice()
        $synth.Speak($env:NEON_TTS_TEXT)
    } finally {
        $synth.Dispose()
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

_VOICES_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        foreach ($installed in $synth.GetInstalledVoices()) {
            if ($installed.Enabled) { [Console]::Out.WriteLine($installed.VoiceInfo.Name) }
        }
    } finally {
        $synth.Dispose()
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""


class TextToSpeech(ABC):
    """Base class for speech output."""

    name: str = "tts"
    #: False when replies are only printed (no voice is available or it is turned off).
    available: bool = True

    @abstractmethod
    def speak(self, text: str) -> None:
        """Say ``text`` aloud and return when done.

        Raises :class:`~neon.voice.errors.VoiceError` with a readable message.
        """

    def voices(self) -> list[str]:
        """Names of the installed voices, when the backend can list them."""
        return []

    def describe(self) -> str:
        return self.name


class SilentSpeech(TextToSpeech):
    """No speech output: replies are printed only."""

    name = "off"
    available = False

    def __init__(self, reason: str = "") -> None:
        self.reason = reason

    def speak(self, text: str) -> None:
        return None

    def describe(self) -> str:
        return f"off ({self.reason})" if self.reason else "off"


class WindowsSpeech(TextToSpeech):
    """The voices built into Windows (``System.Speech``), via Windows PowerShell."""

    name = "Windows speech"

    def __init__(self, powershell: str, *, voice: str = "", rate: int = 0) -> None:
        self.powershell = powershell
        self.voice = voice
        self.rate = max(-10, min(10, rate))
        self._warned: set[str] = set()

    def speak(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        env = {
            **os.environ,
            "NEON_TTS_TEXT": text,
            "NEON_TTS_VOICE": self.voice,
            "NEON_TTS_RATE": str(self.rate),
        }
        completed = _run(self._command(_SPEAK_SCRIPT), env=env, timeout=_speech_timeout(text))
        message = _error_text(completed.stderr)
        if completed.returncode != 0:
            raise VoiceError(
                f"Windows could not speak ({message or f'exit code {completed.returncode}'}). "
                "Check that a speaker or headphones are connected and not muted."
            )
        if message and message not in self._warned:
            self._warned.add(message)
            log.warning("%s", message)

    def voices(self) -> list[str]:
        try:
            completed = _run(self._command(_VOICES_SCRIPT), env=dict(os.environ), timeout=30)
        except VoiceError:
            return []
        if completed.returncode != 0:
            return []
        return [line.strip() for line in completed.stdout.splitlines() if line.strip()]

    def describe(self) -> str:
        return f"{self.name} ({self.voice})" if self.voice else self.name

    def _command(self, script: str) -> list[str]:
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return [self.powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


class CommandSpeech(TextToSpeech):
    """A speech program that reads text from standard input (``say``, ``espeak-ng``)."""

    def __init__(self, program: str, *, voice: str = "", rate: int = 0) -> None:
        self.program = program
        self.voice = voice
        self.rate = max(-10, min(10, rate))
        self.name = Path(program).stem

    def command(self) -> list[str]:
        words_per_minute = str(round(_BASE_WORDS_PER_MINUTE * 1.08**self.rate))
        if self.name == "say":
            command = [self.program]  # reads standard input when given no text
            if self.voice:
                command += ["-v", self.voice]
            if self.rate:
                command += ["-r", words_per_minute]
            return command
        command = [self.program, "--stdin"]
        if self.voice:
            command += ["-v", self.voice]
        if self.rate:
            command += ["-s", words_per_minute]
        return command

    def speak(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        completed = _run(self.command(), input_text=text, timeout=_speech_timeout(text))
        if completed.returncode != 0:
            message = _error_text(completed.stderr) or f"exit code {completed.returncode}"
            raise VoiceError(f"{self.name} could not speak ({message}).")

    def describe(self) -> str:
        return f"{self.name} ({self.voice})" if self.voice else self.name


def create_tts(settings: VoiceSettings) -> TextToSpeech:
    """Pick the best offline voice for this computer."""
    if settings.tts == "off":
        return SilentSpeech("NEON_TTS=off")
    if sys.platform == "win32":
        powershell = find_powershell()
        if powershell is None:
            return SilentSpeech("Windows PowerShell was not found")
        return WindowsSpeech(powershell, voice=settings.tts_voice, rate=settings.tts_rate)
    programs = ("say",) if sys.platform == "darwin" else ("espeak-ng", "espeak")
    for program in programs:
        path = shutil.which(program)
        if path:
            return CommandSpeech(path, voice=settings.tts_voice, rate=settings.tts_rate)
    return SilentSpeech("no offline voice found; install espeak-ng to hear replies")


def find_powershell() -> str | None:
    """Windows PowerShell 5.1, which (unlike PowerShell 7) includes System.Speech."""
    system_root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    path = os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(path):
        return path
    return shutil.which("powershell.exe") or shutil.which("powershell")


def speakable_text(text: str, limit: int = MAX_SPOKEN_CHARS) -> str:
    """Turn a reply into plain sentences that sound right when read aloud.

    Markdown symbols, code blocks and links are removed, and very long replies
    are cut at a sentence boundary with a pointer to the screen.
    """
    cleaned = re.sub(r"```.*?(```|$)", " (code shown on screen) ", text, flags=re.DOTALL)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cleaned)  # [text](url)
    cleaned = re.sub(r"https?://\S+", "a link on screen", cleaned)
    cleaned = re.sub(r"(\*\*|__|~~)(\S.*?)\1", r"\2", cleaned)
    cleaned = re.sub(r"(?<![\w*])([*_])(\S(?:[^*_\n]*\S)?)\1(?![\w*])", r"\2", cleaned)
    cleaned = re.sub(r"(?<=[\d)])\s*\*\s*(?=[\d(])", " times ", cleaned)
    cleaned = re.sub(r"(?<=[\d)])\s*\^\s*(?=[\d(])", " to the power of ", cleaned)
    lines = []
    for raw in cleaned.splitlines():
        line = re.sub(r"^\s*(#{1,6}\s+|>\s*|[-*+•]\s+|\d+[.)]\s+)", "", raw).strip()
        line = re.sub(r"\s*\|\s*", ", ", line.strip().strip("|")).strip(" ,")
        if not line or set(line) <= set("-=_*,: "):
            continue
        if line[-1] not in ".!?:;,":
            line += "."
        lines.append(line)
    spoken = " ".join(" ".join(lines).split())
    if len(spoken) <= limit:
        return spoken
    cut = spoken[:limit]
    boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if boundary >= limit // 3:
        cut = cut[: boundary + 1]
    else:
        cut = cut.rsplit(" ", 1)[0].rstrip(",;:") + "..."
    return f"{cut} {ON_SCREEN_NOTE}"


def _run(
    command: list[str],
    *,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            input=input_text,
            stdin=subprocess.DEVNULL if input_text is None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise VoiceError(f"The speech program {command[0]} was not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise VoiceError("Speaking took too long and was stopped.") from exc
    except OSError as exc:
        raise VoiceError(f"Could not start the speech program {command[0]}: {exc}") from exc


def _speech_timeout(text: str) -> float:
    # Generous: about 8 characters a second, plus time for the voice to start.
    return 30.0 + len(text) / 8


def _error_text(stderr: str | None) -> str:
    """The useful part of a speech program's error output."""
    lines = []
    for line in (stderr or "").splitlines():
        line = line.strip()
        # Windows PowerShell may add serialized progress records ("#< CLIXML").
        if not line or line.startswith(("#< CLIXML", "<Objs")):
            continue
        lines.append(line)
    return " ".join(lines)[:300]
