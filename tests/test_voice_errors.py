"""Importing the optional voice packages, and the messages when that fails."""

from __future__ import annotations

import sys

import pytest

from neon.voice import errors
from neon.voice.errors import (
    INSTALL_COMMAND,
    MISSING_EXTRA_MESSAGE,
    VC_REDIST_URL,
    VoiceDependencyError,
    VoiceError,
    load_failure_message,
    require,
)


def test_install_command_is_exact() -> None:
    assert INSTALL_COMMAND == 'python -m pip install -e ".[voice]"'
    assert MISSING_EXTRA_MESSAGE == f"Voice mode needs extra packages. Install them with: {INSTALL_COMMAND}"
    assert "\n" not in MISSING_EXTRA_MESSAGE


def test_require_returns_installed_modules() -> None:
    assert require("json") is sys.modules["json"]


def test_missing_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(VoiceDependencyError) as info:
        require("sounddevice")
    assert str(info.value) == MISSING_EXTRA_MESSAGE
    assert isinstance(info.value, VoiceError)


def test_missing_dependency_of_a_package(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(name: str) -> None:
        raise ModuleNotFoundError("No module named 'av'", name="av")

    monkeypatch.setattr(errors.importlib, "import_module", fail)
    with pytest.raises(VoiceDependencyError, match="Install them with"):
        require("faster_whisper")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ImportError("DLL load failed while importing _ext: The specified module could not be found."), VC_REDIST_URL),
        (OSError("PortAudio library not found"), "sudo apt install libportaudio2"),
        (ImportError("cannot import name 'x' from 'y'"), "--force-reinstall"),
    ],
)
def test_broken_installs_get_a_specific_fix(monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str) -> None:
    def fail(name: str) -> None:
        raise error

    monkeypatch.setattr(errors.importlib, "import_module", fail)
    with pytest.raises(VoiceDependencyError) as info:
        require("ctranslate2")
    message = str(info.value)
    assert message.startswith("The voice package 'ctranslate2' is installed but could not be loaded (")
    assert expected in message
    assert "\n" not in message


def test_windows_dll_errors_without_the_usual_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(errors.sys, "platform", "win32")
    message = load_failure_message("onnxruntime", OSError("[WinError 126] Could not load onnxruntime.dll"))
    assert VC_REDIST_URL in message


def test_empty_error_text() -> None:
    assert "(ImportError)" in load_failure_message("numpy", ImportError())
