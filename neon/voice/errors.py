"""Voice errors and the guarded import of the optional voice packages."""

from __future__ import annotations

import importlib
import sys
from types import ModuleType

#: The command that installs the optional voice packages (run it in the NEON folder).
INSTALL_COMMAND = 'python -m pip install -e ".[voice]"'
MISSING_EXTRA_MESSAGE = f"Voice mode needs extra packages. Install them with: {INSTALL_COMMAND}"
VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"


class VoiceError(Exception):
    """A voice problem (microphone, speech model, speech output).

    ``str(error)`` is a message suitable for the user.
    """


class VoiceDependencyError(VoiceError):
    """The optional voice packages are missing or cannot be loaded."""


def require(module: str) -> ModuleType:
    """Import one of the optional voice packages, or explain how to fix it.

    Raises :class:`VoiceDependencyError` with :data:`MISSING_EXTRA_MESSAGE` when
    the package is not installed, and with a specific fix when it is installed
    but fails to load (for example a missing Windows runtime library).
    """
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        raise VoiceDependencyError(MISSING_EXTRA_MESSAGE) from exc
    except (ImportError, OSError) as exc:
        raise VoiceDependencyError(load_failure_message(module, exc)) from exc


def load_failure_message(module: str, exc: BaseException) -> str:
    """Explain an installed voice package that fails to import."""
    detail = str(exc).strip() or type(exc).__name__
    lowered = detail.lower()
    if "dll load failed" in lowered or (sys.platform == "win32" and "dll" in lowered):
        fix = (
            "Install the Microsoft Visual C++ Redistributable (x64) from "
            f"{VC_REDIST_URL}, restart PowerShell and try again."
        )
    elif "portaudio" in lowered:
        fix = (
            "Install the PortAudio library (Debian/Ubuntu: sudo apt install libportaudio2, "
            "macOS: brew install portaudio)."
        )
    else:
        fix = 'Reinstall the voice packages with: python -m pip install --force-reinstall -e ".[voice]"'
    return f"The voice package '{module}' is installed but could not be loaded ({detail}). {fix}"
