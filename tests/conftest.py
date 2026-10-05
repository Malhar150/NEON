"""Shared fixtures. Tests never touch the network or the real .env file."""

from __future__ import annotations

import os
import select
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

import pytest

from neon.pc import system as pc_system
from neon.pc.mock import FakeWindows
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
        yield "desktop"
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
