"""data/neon.log: problems are written there in full, the terminal stays quiet."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import pytest

from neon import logs


def test_the_log_file_records_problems_in_full(tmp_path: Path) -> None:
    log = logging.getLogger("neon.test")
    with logs.log_file(tmp_path / "data") as path:
        assert path == tmp_path / "data" / "neon.log"
        assert logs.current_log_file() == path
        log.info("Microphone: Microphone Array (Realtek(R) Au")
        try:
            raise OSError("device vanished")
        except OSError:
            log.error("Listening failed", exc_info=True)
        log.debug("not written without --debug")
    assert logs.current_log_file() is None
    log.error("written after the block ended")
    saved = path.read_text(encoding="utf-8")
    assert "NEON " in saved and " started: Python " in saved
    assert "INFO    neon.test: Microphone: Microphone Array (Realtek(R) Au" in saved
    assert "ERROR   neon.test: Listening failed" in saved
    assert "Traceback (most recent call last):" in saved and "OSError: device vanished" in saved
    assert "not written" not in saved
    assert "after the block" not in saved


def test_debug_writes_everything(tmp_path: Path) -> None:
    with logs.log_file(tmp_path, debug=True) as path:
        logging.getLogger("neon.test").debug("a detail")
    assert path is not None and "a detail" in path.read_text(encoding="utf-8")


def test_errors_in_background_threads_are_not_lost(tmp_path: Path) -> None:
    previous = threading.excepthook
    with logs.log_file(tmp_path) as path:

        def broken() -> None:
            raise RuntimeError("lost in a thread")

        thread = threading.Thread(target=broken, name="neon-test-thread")
        thread.start()
        thread.join()
    assert threading.excepthook is previous
    saved = path.read_text(encoding="utf-8") if path else ""
    assert "Unexpected error in neon-test-thread" in saved
    assert "RuntimeError: lost in a thread" in saved


def test_an_unwritable_folder_is_not_fatal(tmp_path: Path) -> None:
    blocker = tmp_path / "data"
    blocker.write_text("a file where the folder should be", encoding="utf-8")
    with logs.log_file(blocker) as path:
        assert path is None
        assert logs.current_log_file() is None


def test_the_console_never_shows_tracebacks_without_debug() -> None:
    record = logging.LogRecord("neon", logging.ERROR, __file__, 1, "boom", None, None)
    assert logs._without_tracebacks(record)
    try:
        raise ValueError("x")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    assert not logs._without_tracebacks(record)


@pytest.mark.parametrize("windows", [True, False])
def test_where_points_inside_the_neon_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows: bool) -> None:
    monkeypatch.setattr(logs.sys, "platform", "win32" if windows else "linux")
    inside = tmp_path / "data" / "neon.log"
    expected = "data\\neon.log" if windows else "data/neon.log"
    assert logs.where(inside, project_root=tmp_path) == expected
    assert logs.details_hint(inside, project_root=tmp_path) == f"Details are saved in {expected}."
    outside = tmp_path / "elsewhere" / "neon.log"
    assert logs.where(outside, project_root=tmp_path / "NEON") == str(outside)
    assert logs.details_hint(None) == ""
