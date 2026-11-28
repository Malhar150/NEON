"""Thin wrappers around the operating system, used by the PC skills.

Everything that touches Windows lives here so the skills stay easy to read and
the tests can replace these functions with fakes. Nothing here goes through a
shell: arguments are passed as lists, so a model-chosen string can never be
run as a command.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass

# Windows virtual-key codes for the media keys.
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002


class NotSupported(RuntimeError):
    """The action is not available on this operating system."""


def is_windows() -> bool:
    return sys.platform == "win32"


def require_windows(what: str) -> None:
    if not is_windows():
        raise NotSupported(f"{what} only works on Windows (this is {sys.platform})")


def launch(target: str) -> None:
    """Open an app, file or URI (``ms-settings:``) the way double-clicking would."""
    require_windows("Opening apps")
    if target.endswith(":") or "://" in target:
        os.startfile(target)  # type: ignore[attr-defined]  # Windows only
        return
    os.startfile(shutil.which(target) or target)  # type: ignore[attr-defined]


def open_url(url: str) -> bool:
    """Open a web page in the default browser. Works on every OS."""
    return webbrowser.open(url, new=2)


def press_key(vk: int, times: int = 1) -> None:
    """Press and release a virtual key ``times`` times (media and volume keys)."""
    require_windows("Media and volume control")
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for _ in range(max(1, times)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def lock_workstation() -> None:
    require_windows("Locking the PC")
    import ctypes

    if not ctypes.windll.user32.LockWorkStation():  # type: ignore[attr-defined]
        raise OSError("Windows refused to lock the workstation")


def run(command: list[str]) -> str:
    """Run a program (never through a shell) and return its output."""
    completed = subprocess.run(  # noqa: S603 - fixed argument lists only
        command, capture_output=True, text=True, timeout=20, check=False
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise OSError(detail or f"{command[0]} exited with code {completed.returncode}")
    return completed.stdout.strip()


@dataclass(frozen=True)
class Battery:
    percent: int | None
    plugged_in: bool | None


def battery() -> Battery | None:
    """Battery level on Windows laptops; None on desktops or other systems."""
    if not is_windows():
        return None
    import ctypes
    from ctypes import wintypes

    class SYSTEM_POWER_STATUS(ctypes.Structure):  # noqa: N801 - Windows name
        _fields_ = [
            ("ACLineStatus", wintypes.BYTE),
            ("BatteryFlag", wintypes.BYTE),
            ("BatteryLifePercent", wintypes.BYTE),
            ("SystemStatusFlag", wintypes.BYTE),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):  # type: ignore[attr-defined]
        return None
    flag = status.BatteryFlag & 0xFF
    if flag == 128 or flag == 255:  # no battery / unknown
        return None
    percent = status.BatteryLifePercent & 0xFF
    line = status.ACLineStatus & 0xFF
    return Battery(
        percent=None if percent == 255 else percent,
        plugged_in=None if line == 255 else line == 1,
    )


def disk_usage(path: str) -> tuple[int, int]:
    """(free bytes, total bytes) for the drive that holds ``path``."""
    usage = shutil.disk_usage(path)
    return usage.free, usage.total


def home_drive() -> str:
    return os.environ.get("SystemDrive", "C:") + "\\" if is_windows() else os.path.expanduser("~")
