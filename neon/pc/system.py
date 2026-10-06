"""Every call Neon makes to Windows for PC control, in one place.

The PC skills (``neon/skills/pc.py``) never run a command written by the
model. Programs are fixed (``shutdown.exe``, ``explorer.exe``, Windows
PowerShell running one of Neon's own scripts), and the user's words (an app
name, a folder, a number) only reach them as separate arguments, or as
environment variables that the scripts read as plain text. Nothing is ever run
through a shell, so quotes, ``;``, ``&``, ``|`` or ``$()`` in a name are just
characters.

:class:`System` takes the operating-system functions it uses as arguments, so
the tests can hand it recording fakes (``neon/pc/mock.py``) and check every
command exactly, without launching anything.
"""

from __future__ import annotations

import base64
import ctypes
import logging
import ntpath
import os
import subprocess
import sys
import threading
from typing import Any, Callable, Mapping

from neon.skills.registry import SkillContext, SkillError
from neon.voice.tts import find_powershell

log = logging.getLogger(__name__)

NOT_WINDOWS = "PC control only works on Windows, so nothing was done."
POWERSHELL_TIMEOUT = 30.0
CREATE_NO_WINDOW = 0x08000000  # run PowerShell without flashing a console window

# keybd_event flags.
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

Runner = Callable[..., "subprocess.CompletedProcess[str]"]
StartFile = Callable[..., None]


class PCError(SkillError):
    """A PC-control problem. ``str(error)`` is a whole sentence for the user."""


class SystemPowerStatus(ctypes.Structure):
    """SYSTEM_POWER_STATUS, filled in by GetSystemPowerStatus."""

    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_uint32),
        ("BatteryFullLifeTime", ctypes.c_uint32),
    ]


class System:
    """The operating system, as far as PC control needs it.

    With no arguments it is the real computer. Tests pass fakes for the
    functions that would touch it: ``run`` (``subprocess.run``), ``startfile``
    (``os.startfile``), ``user32`` and ``kernel32`` (the Windows libraries,
    normally from ``ctypes``) and ``environ``.
    """

    def __init__(
        self,
        *,
        windows: bool | None = None,
        environ: Mapping[str, str] | None = None,
        run: Runner | None = None,
        startfile: StartFile | None = None,
        user32: Any = None,
        kernel32: Any = None,
        powershell: str | None = None,
        pid: int | None = None,
    ) -> None:
        #: True on Windows: every PC skill refuses politely anywhere else.
        self.windows = sys.platform == "win32" if windows is None else windows
        self.environ: Mapping[str, str] = os.environ if environ is None else environ
        #: Neon's own process id (the window and terminal it runs in are never closed).
        self.pid = os.getpid() if pid is None else pid
        self._run = run if run is not None else subprocess.run
        self._startfile = startfile
        self._user32 = user32
        self._kernel32 = kernel32
        self._powershell = powershell

    # -- basics -------------------------------------------------------------------

    def require_windows(self) -> None:
        """Raise :class:`PCError` with the "only works on Windows" message elsewhere."""
        if not self.windows:
            raise PCError(NOT_WINDOWS)

    @property
    def system_root(self) -> str:
        return self.environ.get("SystemRoot") or self.environ.get("SYSTEMROOT") or r"C:\Windows"

    def windows_program(self, *parts: str) -> str:
        """The full path of a program that comes with Windows, such as System32\\shutdown.exe."""
        return ntpath.join(self.system_root, *parts)

    # -- starting things ---------------------------------------------------------------

    def start(self, target: str, operation: str | None = None) -> None:
        """Open a program, folder, shortcut or address, as double-clicking it would.

        ``target`` is one of Neon's own (``notepad.exe``, ``ms-settings:``), a
        shortcut or folder that was checked to exist, or a checked web address.
        It goes to Windows as one argument (ShellExecute), never through a shell.
        Raises OSError when Windows cannot open it.
        """
        self.require_windows()
        startfile = self._startfile if self._startfile is not None else getattr(os, "startfile", None)
        if startfile is None:
            raise PCError(NOT_WINDOWS)
        log.info("Opening %s%s", target, f" ({operation})" if operation else "")
        if operation:
            startfile(target, operation)
        else:
            startfile(target)

    def run(
        self, command: list[str], *, env: Mapping[str, str] | None = None, timeout: float = POWERSHELL_TIMEOUT
    ) -> subprocess.CompletedProcess[str]:
        """Run a program with an argument list (no shell) and capture what it prints."""
        self.require_windows()
        name = ntpath.basename(command[0])
        options: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
        }
        if env is not None:
            options["env"] = dict(env)
        if self.windows:
            options["creationflags"] = CREATE_NO_WINDOW
        try:
            return self._run(command, **options)
        except FileNotFoundError:
            raise PCError(f"{name} was not found on this PC.") from None
        except subprocess.TimeoutExpired:
            raise PCError(f"{name} took too long and was stopped.") from None
        except OSError as exc:
            raise PCError(f"{name} could not start ({exc}).") from None

    def powershell(
        self, script: str, values: Mapping[str, str] | None = None, *, timeout: float = POWERSHELL_TIMEOUT
    ) -> str:
        """Run one of Neon's own PowerShell scripts and return what it printed.

        ``script`` is always a constant from this package. ``values`` (an app
        name, a number) become environment variables named ``NEON_...``; the
        script reads them as plain text, so they can never run as code.
        Raises :class:`PCError` with PowerShell's message when the script fails.
        """
        self.require_windows()
        program = self.powershell_program()
        env = dict(self.environ)
        for key, value in (values or {}).items():
            if not key.startswith("NEON_") or not isinstance(value, str):
                raise ValueError(f"bad PowerShell value {key!r}")
            env[key] = value.replace("\x00", "")  # a NUL cannot be in an environment variable
        completed = self.run(powershell_command(program, script), env=env, timeout=timeout)
        if completed.returncode != 0:
            raise PCError(error_text(completed.stderr) or f"PowerShell stopped with exit code {completed.returncode}")
        return completed.stdout or ""

    def powershell_program(self) -> str:
        if self._powershell is None:
            self._powershell = find_powershell() or ""
        if not self._powershell:
            raise PCError("Windows PowerShell was not found on this PC, so nothing was done.")
        return self._powershell

    # -- the Windows libraries ---------------------------------------------------------

    def user32(self) -> Any:
        if self._user32 is None:
            self._user32 = _windows_library("user32")
        return self._user32

    def kernel32(self) -> Any:
        if self._kernel32 is None:
            self._kernel32 = _windows_library("kernel32")
        return self._kernel32

    def press_key(self, key: int, times: int = 1) -> None:
        """Press (and release) a key such as Volume Up, ``times`` times."""
        self.require_windows()
        user32 = self.user32()
        for _ in range(times):
            user32.keybd_event(key, 0, KEYEVENTF_EXTENDEDKEY, 0)
            user32.keybd_event(key, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)

    def lock(self) -> bool:
        """Lock the computer (the sign-in screen). True when Windows did it."""
        self.require_windows()
        return bool(self.user32().LockWorkStation())

    def power_status(self) -> SystemPowerStatus:
        """The battery and power-supply state."""
        self.require_windows()
        status = SystemPowerStatus()
        if not self.kernel32().GetSystemPowerStatus(ctypes.byref(status)):
            raise PCError("Windows didn't report the battery status.")
        return status


def powershell_command(program: str, script: str) -> list[str]:
    """The argument list that runs ``script`` in Windows PowerShell, without a profile or prompts."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [program, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def error_text(stderr: str | None) -> str:
    """The useful part of PowerShell's error output."""
    lines = []
    for line in (stderr or "").splitlines():
        line = line.strip()
        # Windows PowerShell may add serialized progress records ("#< CLIXML").
        if not line or line.startswith(("#< CLIXML", "<Objs")):
            continue
        lines.append(line)
    return " ".join(lines)[:300]


def require_yes(context: SkillContext | None, question: str, task: str) -> None:
    """Ask the user ``question``; return only on a clear yes.

    ``task`` says what would be done ("close Notepad"). Without a yes, raises
    :class:`PCError` saying that it was not done, so nothing destructive ever
    runs unless the user agreed.
    """
    answer = context.confirm(question) if context is not None else None
    if answer is None:
        raise PCError(f"I need your OK before I {task}, and I can't ask you here, so nothing was done.")
    if not answer:
        raise PCError(f"OK, I didn't {task}.")


def _windows_library(name: str) -> Any:
    try:
        return getattr(ctypes, "windll").LoadLibrary(name)
    except (AttributeError, OSError):
        raise PCError(NOT_WINDOWS) from None


# -- the system the skills use -----------------------------------------------------------

_current: System | None = None
_lock = threading.Lock()


def current() -> System:
    """The computer the PC skills control (the real one, unless :func:`use` changed it)."""
    global _current
    with _lock:
        if _current is None:
            _current = System()
        return _current


def use(system: System | None) -> System | None:
    """Make the PC skills use ``system`` (None goes back to the real one). Returns the previous one."""
    global _current
    with _lock:
        previous, _current = _current, system
    return previous
