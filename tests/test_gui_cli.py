"""``python cli.py --gui`` start-up problems, without a display."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

import cli
from neon.gui import app
from neon.gui.app import TKINTER_MISSING_MESSAGE, GuiDependencyError, load_toolkit, voice_extra_installed
from tests.conftest import ROOT


def run_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, *args: str
) -> tuple[int, str, str]:
    monkeypatch.setenv("NEON_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = cli.main(["--env-file", str(tmp_path / "missing.env"), "--provider", "mock", "--gui", *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def hide_tkinter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make tkinter look uninstalled (even where it is installed)."""
    for module in ("tkinter", "_tkinter", "neon.gui.window"):
        monkeypatch.setitem(sys.modules, module, None)


class FakeTclError(Exception):
    pass


def fake_toolkit(error: str) -> tuple[ModuleType, Any]:
    """A tkinter whose Tk() fails like it does without a display."""
    module = ModuleType("tkinter")

    def tk(className: str = "") -> None:  # noqa: N803 - tkinter's own spelling
        raise FakeTclError(error)

    module.Tk = tk  # type: ignore[attr-defined]
    module.TclError = FakeTclError  # type: ignore[attr-defined]
    return module, object


# -- tkinter is missing ----------------------------------------------------------------------


def test_missing_tkinter_is_one_clear_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    hide_tkinter(monkeypatch)
    code, out, err = run_cli(monkeypatch, capsys, tmp_path)
    assert code == 1
    assert err == TKINTER_MISSING_MESSAGE + "\n"
    assert "tcl/tk and IDLE" in err and "sudo apt install python3-tk" in err
    assert out == ""


def test_missing_tkinter_as_a_subprocess(tmp_path: Path) -> None:
    """``python cli.py --gui`` without tkinter: one line, exit code 1, no traceback."""
    cli_path = str(ROOT / "cli.py")
    script = "\n".join(
        [
            "import runpy, sys",
            f"sys.path.insert(0, {str(ROOT)!r})",
            "for name in ('tkinter', '_tkinter'):",
            "    sys.modules[name] = None",
            f"sys.argv = [{cli_path!r}, '--gui', '--env-file', {str(tmp_path / 'missing.env')!r}]",
            f"runpy.run_path({cli_path!r}, run_name='__main__')",
        ]
    )
    env = {
        **os.environ,
        "NEON_PROVIDER": "mock",
        "NEON_DATA_DIR": str(tmp_path / "data"),
        "PYTHONIOENCODING": "utf-8",
    }
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    assert completed.returncode == 1
    assert completed.stderr.strip() == TKINTER_MISSING_MESSAGE
    assert completed.stdout == ""


def test_load_toolkit_explains_a_missing_tkinter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "_tkinter", None)
    with pytest.raises(GuiDependencyError, match="tcl/tk and IDLE"):
        load_toolkit()


def test_load_toolkit_does_not_hide_other_import_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("tkinter", reason="tkinter is not installed in this Python")

    def broken(name: str, *args: object, **kwargs: object) -> ModuleType:
        if name == "neon.gui.window":
            raise ImportError("cannot import name 'oops'", name="neon.gui.theme")
        return real(name)

    real = app.importlib.import_module
    monkeypatch.setattr(app.importlib, "import_module", broken)
    with pytest.raises(ImportError, match="oops"):
        load_toolkit()


def test_load_toolkit_returns_the_window() -> None:
    pytest.importorskip("tkinter", reason="tkinter is not installed in this Python")
    tk, window_class = load_toolkit()
    assert tk.__name__ == "tkinter"
    assert window_class.__name__ == "NeonWindow"


# -- other start-up problems -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            "no display name and no $DISPLAY environment variable",
            "Could not open the window (no display name and no $DISPLAY environment variable). "
            "The window needs a desktop session; in a terminal without one, use: python cli.py",
        ),
        (
            "Can't find a usable init.tcl in the following directories: C:/x",
            "Could not open the window (Can't find a usable init.tcl in the following directories: C:/x). "
            "Parts of tkinter are missing from this Python: run the Python installer again and choose "
            "Repair, or Modify and tick 'tcl/tk and IDLE'.",
        ),
        ("something odd", "Could not open the window (something odd). To chat in the terminal instead, use: python cli.py"),
    ],
)
def test_the_window_cannot_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, error: str, expected: str
) -> None:
    monkeypatch.setattr(app, "load_toolkit", lambda: fake_toolkit(error))
    code, out, err = run_cli(monkeypatch, capsys, tmp_path)
    assert code == 1
    assert err.strip() == expected
    assert "Traceback" not in out + err


def test_the_window_cannot_open_with_debug(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(app, "load_toolkit", lambda: fake_toolkit("no display"))
    with pytest.raises(FakeTclError):
        run_cli(monkeypatch, capsys, tmp_path, "--debug")


def test_neon_cannot_start(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("bad skills folder")

    monkeypatch.setattr(app, "load_toolkit", lambda: fake_toolkit("unused"))
    monkeypatch.setattr(app, "build_agent", broken)
    code, _, err = run_cli(monkeypatch, capsys, tmp_path)
    assert code == 1
    assert err.strip() == "Could not start Neon: bad skills folder"
    with pytest.raises(RuntimeError, match="bad skills folder"):
        run_cli(monkeypatch, capsys, tmp_path, "--debug")


def test_a_window_error_is_one_line(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    destroyed: list[bool] = []
    root = SimpleNamespace(destroy=lambda: destroyed.append(True))
    module = ModuleType("tkinter")
    module.Tk = lambda className="": root  # type: ignore[attr-defined]
    module.TclError = FakeTclError  # type: ignore[attr-defined]

    def window_class(*args: object, **kwargs: object) -> None:
        raise RuntimeError("canvas exploded")

    monkeypatch.setattr(app, "load_toolkit", lambda: (module, window_class))
    code, _, err = run_cli(monkeypatch, capsys, tmp_path)
    assert code == 1
    assert err.strip() == "The window stopped because of an error: canvas exploded"
    assert destroyed == [True]


def test_gui_and_voice_options_are_exclusive(capsys: pytest.CaptureFixture[str]) -> None:
    for other in ("--voice", "--voice-check"):
        with pytest.raises(SystemExit) as info:
            cli.main(["--gui", other])
        assert info.value.code == 2
        assert "not allowed with argument" in capsys.readouterr().err


def test_help_mentions_the_window(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        cli.main(["--help"])
    assert info.value.code == 0
    assert "--gui" in capsys.readouterr().out


# -- is the voice extra installed? --------------------------------------------------------------


def test_voice_extra_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    found = {"faster_whisper", "sounddevice", "numpy"}
    monkeypatch.setattr(app.importlib.util, "find_spec", lambda name: object() if name in found else None)
    assert voice_extra_installed()
    found.discard("sounddevice")
    assert not voice_extra_installed()


def test_voice_extra_hidden_or_broken(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert not voice_extra_installed()

    def broken(name: str) -> None:
        raise ValueError("numpy.__spec__ is None")

    monkeypatch.delitem(sys.modules, "numpy")
    monkeypatch.setattr(app.importlib.util, "find_spec", broken)
    assert not voice_extra_installed()
