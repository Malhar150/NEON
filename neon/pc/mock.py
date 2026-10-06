"""A pretend Windows PC for the tests: it records every call and launches nothing.

:class:`FakeWindows` is a real :class:`~neon.pc.system.System` whose
operating-system functions are fakes, so the code that builds each command
runs exactly as it would on Windows, and the tests can check the result:

* ``calls``: everything, in order, such as ``("start", "notepad.exe")``,
  ``("run", [...shutdown.exe, "/s", "/t", "0"])``, ``("powershell", script,
  {"NEON_...": "..."})``, ``("keybd_event", 0xAF, 0, 1, 0)`` and ``("lock",)``;
* ``commands``: the exact argument lists given to ``subprocess.run`` (and
  ``run_options`` the options, so the tests can check that no shell is used).

PowerShell scripts answer with what ``answers`` holds for them (a string, a
``(exit code, output, error)`` tuple, an exception, or a function of the
``NEON_...`` values that returns one of those).
"""

from __future__ import annotations

import base64
import subprocess
from typing import Any, Callable, Mapping, Union

from neon.pc.system import KEYEVENTF_KEYUP, System

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
FAKE_PID = 4242

Answer = Union[str, tuple[int, str, str], BaseException]
AnswerSource = Union[Answer, Callable[[dict[str, str]], Answer]]


class FakeWindows(System):
    """A Windows PC that only pretends: see the module docstring."""

    def __init__(self, *, environ: Mapping[str, str] | None = None, windows: bool = True) -> None:
        #: Everything the skills did, in order.
        self.calls: list[tuple[Any, ...]] = []
        #: Every argument list given to subprocess.run, and the options it was given.
        self.commands: list[list[str]] = []
        self.run_options: list[dict[str, Any]] = []
        #: What each PowerShell script prints (see the module docstring).
        self.answers: dict[str, AnswerSource] = {}
        #: What shutdown.exe and other programs answer: (exit code, output, error).
        self.program_result: tuple[int, str, str] = (0, "", "")
        #: Targets that Windows "cannot open": target -> the OSError to raise.
        self.start_errors: dict[str, OSError] = {}
        #: What LockWorkStation returns.
        self.lock_result = 1
        #: The battery, as GetSystemPowerStatus reports it.
        self.battery: dict[str, int] = {
            "ACLineStatus": 0,
            "BatteryFlag": 0,
            "BatteryLifePercent": 80,
            "SystemStatusFlag": 0,
            "BatteryLifeTime": 0xFFFFFFFF,
            "BatteryFullLifeTime": 0xFFFFFFFF,
        }
        env = {"SystemRoot": r"C:\Windows", "USERPROFILE": r"C:\Users\malhar"}
        env.update(environ or {})
        super().__init__(
            windows=windows,
            environ=env,
            run=self._run_program,
            startfile=self._startfile_call,
            user32=_FakeUser32(self),
            kernel32=_FakeKernel32(self),
            powershell=POWERSHELL,
            pid=FAKE_PID,
        )

    # -- what the tests look at ---------------------------------------------------------

    @property
    def started(self) -> list[str]:
        """Everything opened with os.startfile, in order."""
        return [call[1] for call in self.calls if call[0] == "start"]

    @property
    def keys(self) -> list[int]:
        """The keys pressed, in order (from the key-down events; each has its key-up too)."""
        return [call[1] for call in self.calls if call[0] == "keybd_event" and not call[3] & KEYEVENTF_KEYUP]

    @property
    def scripts(self) -> list[str]:
        """The PowerShell scripts run, in order."""
        return [call[1] for call in self.calls if call[0] == "powershell"]

    def values(self, index: int = -1) -> dict[str, str]:
        """The NEON_... values given to a PowerShell script (the last one by default)."""
        runs = [call[2] for call in self.calls if call[0] == "powershell"]
        return runs[index]

    # -- the fake operating system --------------------------------------------------------

    def _startfile_call(self, target: str, operation: str | None = None) -> None:
        self.calls.append(("start", target) if operation is None else ("start", target, operation))
        error = self.start_errors.get(target)
        if error is not None:
            raise error

    def _run_program(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        command = list(command)
        self.commands.append(command)
        self.run_options.append(dict(options))
        if command[0] == POWERSHELL:
            script = base64.b64decode(command[command.index("-EncodedCommand") + 1]).decode("utf-16-le")
            env = options.get("env") or {}
            values = {key: value for key, value in env.items() if key.startswith("NEON_")}
            self.calls.append(("powershell", script, values))
            answer = self.answers.get(script, "")
            if callable(answer) and not isinstance(answer, BaseException):
                answer = answer(values)
        else:
            self.calls.append(("run", command))
            answer = self.program_result
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = (0, answer, "") if isinstance(answer, str) else answer
        return subprocess.CompletedProcess(command, code, out, err)


class _FakeUser32:
    def __init__(self, owner: FakeWindows) -> None:
        self.owner = owner

    def keybd_event(self, key: int, scan: int, flags: int, extra: int) -> None:
        self.owner.calls.append(("keybd_event", key, scan, flags, extra))

    def LockWorkStation(self) -> int:  # noqa: N802 - the Windows name
        self.owner.calls.append(("lock",))
        return self.owner.lock_result


class _FakeKernel32:
    def __init__(self, owner: FakeWindows) -> None:
        self.owner = owner

    def GetSystemPowerStatus(self, pointer: Any) -> int:  # noqa: N802 - the Windows name
        self.owner.calls.append(("power status",))
        status = pointer._obj  # the structure passed with ctypes.byref
        for field, value in self.owner.battery.items():
            setattr(status, field, value)
        return 1
