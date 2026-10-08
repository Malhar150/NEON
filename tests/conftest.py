"""Shared fixtures. Tests never touch the network or the real .env file."""

from __future__ import annotations

import os
import select
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Iterator

import pytest

from neon.llm import sizing
from neon.pc import system as pc_system
from neon.pc.mock import FakeWindows
from neon.skills import _http as http_helper
from neon.skills import weather as weather_skill
from neon.skills import web_search as web_search_skill
from neon.skills.registry import SkillContext, SkillRegistry, discover_skills

ROOT = Path(__file__).resolve().parents[1]
NEON_ENV_VARS = (
    "NEON_PROVIDER",
    "NEON_MODEL",
    "NEON_DATA_DIR",
    "NEON_MAX_STEPS",
    "OLLAMA_HOST",
    "OLLAMA_TIMEOUT",
    "NEON_STT_MODEL",
    "NEON_STT_LANGUAGE",
    "NEON_MIC_DEVICE",
    "NEON_SILENCE_SECONDS",
    "NEON_MAX_LISTEN_SECONDS",
    "NEON_SPEECH_THRESHOLD",
    "NEON_TTS",
    "NEON_TTS_VOICE",
    "NEON_TTS_RATE",
    "NEON_CITY",
)
FIXED_NOW = datetime(2026, 10, 4, 18, 30, 15, tzinfo=timezone(timedelta(hours=2)))


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure a developer's own environment cannot change test results."""
    for name in NEON_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_real_pc() -> Iterator[None]:
    """PC skills never touch the real computer in tests: by default they act as if it were not Windows."""
    previous = pc_system.use(pc_system.System(windows=False))
    try:
        yield
    finally:
        pc_system.use(previous)


@pytest.fixture(autouse=True)
def _no_internet(monkeypatch: pytest.MonkeyPatch) -> None:
    """Web search, the weather, maps, Wikipedia and exchange rates never use the real internet in tests."""

    def no_search(query: str, max_results: int = 5) -> list[dict[str, str]]:
        raise web_search_skill.SearchUnavailable(web_search_skill.NO_INTERNET)

    def no_weather(url: str, timeout: float = 10.0) -> object:
        raise weather_skill.WeatherUnavailable("no internet in tests")

    def no_service(url: str, timeout: float = 8.0) -> object:
        raise http_helper.Unavailable("no internet in tests")

    monkeypatch.setattr(web_search_skill, "run_search", no_search)
    monkeypatch.setattr(weather_skill, "fetch_json", no_weather)
    # Distances (road routes), Wikipedia and exchange rates.
    monkeypatch.setattr(http_helper, "get_json", no_service)


@pytest.fixture(autouse=True)
def _unknown_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test machine's memory size never changes results: by default it is unknown (no model tip)."""
    monkeypatch.setattr(sizing, "total_ram_gb", lambda: None)


@pytest.fixture
def fake_pc() -> FakeWindows:
    """A pretend Windows PC that the PC skills use: it records every call and launches nothing."""
    fake = FakeWindows()
    pc_system.use(fake)
    return fake


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def registry(data_dir: Path) -> SkillRegistry:
    return discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir)))


@pytest.fixture
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Freeze the time reported by the get_datetime skill."""
    monkeypatch.setattr("neon.skills.time_date.now", lambda: FIXED_NOW)
    return FIXED_NOW


@pytest.fixture(scope="session")
def gui_display() -> Iterator[str]:
    """A display for the window tests.

    On Linux a private virtual display (Xvfb) is started when Xvfb is installed,
    so no window pops up on your desktop; otherwise the current display is
    used. Windows and macOS always have one. The tests are skipped, with the
    reason, when tkinter or a display is missing.
    """
    try:
        import tkinter  # noqa: F401
    except ImportError:
        pytest.skip("tkinter is not installed in this Python, so the window cannot be tested")
    if sys.platform in ("win32", "darwin"):
        held = steady_tcl_standard_handles() if sys.platform == "win32" else []
        try:
            yield "desktop"
        finally:
            for handle in held:
                handle.close()
        return
    xvfb = shutil.which("Xvfb")
    if xvfb is None:
        if os.environ.get("DISPLAY"):
            yield os.environ["DISPLAY"]
            return
        pytest.skip("no display for the window tests: install Xvfb (sudo apt install xvfb) to run them")

    read_end, write_end = os.pipe()
    process = subprocess.Popen(
        [xvfb, "-displayfd", str(write_end), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
        pass_fds=(write_end,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(write_end)
    number = b""
    try:
        while not number.endswith(b"\n"):
            ready, _, _ = select.select([read_end], [], [], 15)
            chunk = os.read(read_end, 16) if ready else b""
            if not chunk:
                break
            number += chunk
    finally:
        os.close(read_end)
    if not number.strip().isdigit():
        process.kill()
        process.wait()
        pytest.skip("Xvfb did not start, so the window cannot be tested")

    previous = os.environ.get("DISPLAY")
    display = f":{number.decode().strip()}"
    os.environ["DISPLAY"] = display
    try:
        yield display
    finally:
        if previous is None:
            os.environ.pop("DISPLAY", None)
        else:
            os.environ["DISPLAY"] = previous
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            process.kill()


# Windows' GetStdHandle/SetStdHandle numbers for standard input, output and error.
STANDARD_HANDLES = (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4)


def steady_tcl_standard_handles() -> list[IO[bytes]]:
    """Give Tcl standard handles that stay open for the whole test run (Windows).

    Tcl 8.6 (in Python 3.11 on Windows) wraps the process's standard handles in
    its stdin, stdout and stderr channels once per thread, the first time an
    interpreter needs them, and keeps them until the thread ends. pytest's
    output capture replaces those handles at every test phase and closes the
    old ones, and Windows soon gives a closed handle's number to the next file
    that is opened, often one of Tk's own script files. Tcl then takes that file
    for its old stdout and will not read it, so a later window fails to open
    with "couldn't read file ...: no such file or directory".

    So the first interpreter is made while the standard handles point at the NUL
    device, through handles that stay open until the tests end. Neon itself opens
    one window per process and never swaps its standard handles, so the app does
    not need this. Returns the files to close at the end.
    """
    import ctypes
    import msvcrt
    import tkinter

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    kernel32.GetStdHandle.argtypes = [ctypes.c_uint32]
    kernel32.SetStdHandle.restype = ctypes.c_int
    kernel32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    held = [open(os.devnull, "rb"), open(os.devnull, "wb"), open(os.devnull, "wb")]
    previous = [kernel32.GetStdHandle(kind) for kind in STANDARD_HANDLES]
    try:
        for kind, handle in zip(STANDARD_HANDLES, held):
            kernel32.SetStdHandle(kind, msvcrt.get_osfhandle(handle.fileno()))
        tkinter.Tcl().eval("chan names")  # makes this thread's standard channels, on those handles
    finally:
        for kind, handle in zip(STANDARD_HANDLES, previous):
            kernel32.SetStdHandle(kind, handle)
    return held
