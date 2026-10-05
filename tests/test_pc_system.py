"""The Windows layer: exact commands, safe arguments, and polite refusals elsewhere.

Every operating-system function is a fake, so nothing is ever launched.
"""

from __future__ import annotations

import base64
import subprocess
import sys
from typing import Any

import pytest

from neon.pc import system as pc_system
from neon.pc.mock import FAKE_PID, POWERSHELL, FakeWindows
from neon.pc.system import (
    CREATE_NO_WINDOW,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    NOT_WINDOWS,
    PCError,
    System,
    error_text,
    powershell_command,
    require_yes,
)
from neon.skills.registry import SkillContext

SCRIPT = "[Console]::Out.WriteLine($env:NEON_NAME)"
HOSTILE = "\"'; Remove-Item -Recurse C:\\ ; $(Stop-Computer) & calc | more `whoami` %PATH%"


class Recorder:
    """Stands in for subprocess.run: records the call, answers with a prepared result."""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), options))
        result = self.results.pop(0) if self.results else (0, "", "")
        if isinstance(result, BaseException):
            raise result
        return subprocess.CompletedProcess(command, *result)


def windows(run: Recorder) -> System:
    return System(windows=True, environ={"SystemRoot": r"D:\Win"}, run=run, powershell=POWERSHELL, pid=7)


def decode(command: list[str]) -> str:
    return base64.b64decode(command[command.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_powershell_runs_a_fixed_script_without_a_shell_or_a_window() -> None:
    run = Recorder((0, "Notepad\n", ""))
    assert windows(run).powershell(SCRIPT, {"NEON_NAME": "Notepad"}) == "Notepad\n"
    [(command, options)] = run.calls
    assert command == [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", command[-1]]
    assert command == powershell_command(POWERSHELL, SCRIPT)
    assert decode(command) == SCRIPT
    assert "shell" not in options  # never shell=True
    assert options["stdin"] is subprocess.DEVNULL
    assert options["creationflags"] == CREATE_NO_WINDOW
    assert options["capture_output"] and options["encoding"] == "utf-8" and options["errors"] == "replace"
    assert options["env"]["NEON_NAME"] == "Notepad"
    assert options["env"]["SystemRoot"] == r"D:\Win"  # the rest of the environment is kept


def test_hostile_text_only_ever_travels_as_a_value() -> None:
    run = Recorder()
    windows(run).powershell(SCRIPT, {"NEON_NAME": HOSTILE + "\x00"})
    [(command, options)] = run.calls
    assert decode(command) == SCRIPT  # the script is unchanged: the text is not pasted into it
    assert all(HOSTILE not in part for part in command)
    assert options["env"]["NEON_NAME"] == HOSTILE  # a NUL cannot be in an environment variable


def test_only_neon_values_can_be_passed() -> None:
    with pytest.raises(ValueError):
        windows(Recorder()).powershell(SCRIPT, {"PATH": "C:\\evil"})
    with pytest.raises(ValueError):
        windows(Recorder()).powershell(SCRIPT, {"NEON_NUMBER": 3})  # type: ignore[dict-item]


def test_powershell_errors_become_one_readable_sentence() -> None:
    run = Recorder((1, "", "#< CLIXML\n<Objs Version=...>\nGet-StartApps : The term is not recognized.\n"))
    with pytest.raises(PCError, match=r"^Get-StartApps : The term is not recognized\.$"):
        windows(run).powershell(SCRIPT)
    with pytest.raises(PCError, match="exit code 3"):
        windows(Recorder((3, "", ""))).powershell(SCRIPT)
    assert error_text("  \n#< CLIXML\nfirst\n second ") == "first second"


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileNotFoundError(2, "missing"), "shutdown.exe was not found on this PC."),
        (subprocess.TimeoutExpired("shutdown.exe", 30), "shutdown.exe took too long and was stopped."),
        (PermissionError(13, "Access is denied"), "shutdown.exe could not start"),
    ],
)
def test_program_failures_are_explained(error: BaseException, message: str) -> None:
    with pytest.raises(PCError, match=message.replace(".", r"\.")):
        windows(Recorder(error)).run([r"D:\Win\System32\shutdown.exe", "/s"])


def test_without_powershell() -> None:
    system = System(windows=True, environ={}, run=Recorder(), powershell="")
    with pytest.raises(PCError, match="Windows PowerShell was not found"):
        system.powershell(SCRIPT)


def test_programs_that_come_with_windows_use_full_paths() -> None:
    assert windows(Recorder()).windows_program("System32", "shutdown.exe") == r"D:\Win\System32\shutdown.exe"
    assert System(windows=True, environ={}).windows_program("explorer.exe") == r"C:\Windows\explorer.exe"


def test_keys_are_pressed_and_released(fake_pc: FakeWindows) -> None:
    fake_pc.press_key(0xAF, 2)
    down, up = KEYEVENTF_EXTENDEDKEY, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP
    assert fake_pc.calls == [
        ("keybd_event", 0xAF, 0, down, 0),
        ("keybd_event", 0xAF, 0, up, 0),
        ("keybd_event", 0xAF, 0, down, 0),
        ("keybd_event", 0xAF, 0, up, 0),
    ]
    assert fake_pc.keys == [0xAF, 0xAF]


def test_lock_and_the_power_status(fake_pc: FakeWindows) -> None:
    assert fake_pc.lock()
    fake_pc.lock_result = 0
    assert not fake_pc.lock()
    fake_pc.battery["BatteryLifePercent"] = 42
    assert fake_pc.power_status().BatteryLifePercent == 42
    assert fake_pc.calls == [("lock",), ("lock",), ("power status",)]


def test_start_opens_through_windows_not_a_shell(fake_pc: FakeWindows) -> None:
    fake_pc.start("notepad.exe")
    fake_pc.start(r"C:\Users\malhar\Projects", "explore")
    assert fake_pc.calls == [("start", "notepad.exe"), ("start", r"C:\Users\malhar\Projects", "explore")]
    assert fake_pc.commands == []  # nothing ran as a command


def test_everything_refuses_politely_on_other_systems() -> None:
    fake = FakeWindows(windows=False)
    attempts = [
        lambda: fake.start("notepad.exe"),
        lambda: fake.run(["shutdown.exe"]),
        lambda: fake.powershell(SCRIPT),
        lambda: fake.press_key(0xAF),
        lambda: fake.lock(),
        lambda: fake.power_status(),
    ]
    for attempt in attempts:
        with pytest.raises(PCError) as caught:
            attempt()
        assert str(caught.value) == NOT_WINDOWS
    assert fake.calls == [] and fake.commands == []
    assert NOT_WINDOWS == "PC control only works on Windows, so nothing was done."


@pytest.mark.skipif(sys.platform == "win32", reason="checks the real computer when it is not Windows")
def test_the_real_system_is_not_windows_here() -> None:
    real = System()
    assert not real.windows
    with pytest.raises(PCError, match="only works on Windows"):
        real.start("notepad.exe")
    with pytest.raises(PCError, match="only works on Windows"):
        System(windows=True).user32()  # no Windows libraries here


def test_require_yes() -> None:
    asked: list[str] = []

    def answer(value: Any) -> SkillContext:
        def ask(question: str) -> Any:
            asked.append(question)
            if isinstance(value, BaseException):
                raise value
            return value

        return SkillContext(ask=ask)

    require_yes(answer(True), "Close Notepad?", "close Notepad")  # a yes: carry on
    with pytest.raises(PCError, match=r"^OK, I didn't close Notepad\.$"):
        require_yes(answer(False), "Close Notepad?", "close Notepad")
    with pytest.raises(PCError, match="OK, I didn't"):
        require_yes(answer("yes"), "Close Notepad?", "close Notepad")  # only True is a yes
    with pytest.raises(PCError, match="OK, I didn't"):
        require_yes(answer(RuntimeError("no window")), "Close Notepad?", "close Notepad")  # a broken question is a no
    assert asked == ["Close Notepad?"] * 4
    for context in (None, SkillContext()):
        with pytest.raises(PCError, match=r"^I need your OK before I close Notepad, and I can't ask you here"):
            require_yes(context, "Close Notepad?", "close Notepad")


def test_ctrl_c_while_asking_is_not_swallowed() -> None:
    def ask(question: str) -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        require_yes(SkillContext(ask=ask), "Shut down?", "shut down the computer")


def test_the_skills_use_the_current_system() -> None:
    fake = FakeWindows()
    previous = pc_system.use(fake)
    try:
        assert pc_system.current() is fake
        assert fake.pid == FAKE_PID
    finally:
        assert pc_system.use(previous) is fake
