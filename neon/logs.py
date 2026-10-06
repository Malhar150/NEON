"""Neon's log file, ``data/neon.log``: full details of every problem, for sending in.

The window and the terminal show short, plain-English messages. The full story
(tracebacks, the microphone in use, its sound levels, what was downloaded) goes
to the log file instead, so it can be sent along when something does not work.

* :func:`configure_console` sets up the terminal: warnings only, and never a
  traceback unless ``--debug`` is on.
* :func:`log_file` writes Neon's log to a file while it is active, and also
  catches errors in background threads that would otherwise go unnoticed.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

LOG_FILE_NAME = "neon.log"
MAX_LOG_BYTES = 1_000_000  # then neon.log moves to neon.log.1 and a new file starts
CONSOLE_FORMAT = "%(levelname)s: %(message)s"
FILE_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

log = logging.getLogger("neon")

_active: Path | None = None


def configure_console(debug: bool = False) -> None:
    """Warnings (and with ``debug``, everything) in the terminal; tracebacks only with ``debug``."""
    root = logging.getLogger()
    existing = list(root.handlers)
    logging.basicConfig(level=logging.DEBUG if debug else logging.WARNING, format=CONSOLE_FORMAT)
    for handler in root.handlers:
        if handler in existing:
            continue  # someone else's handler (pytest, an embedding app): leave it alone
        handler.setLevel(logging.DEBUG if debug else logging.WARNING)
        if not debug:
            handler.addFilter(_without_tracebacks)


def _without_tracebacks(record: logging.LogRecord) -> bool:
    # A record with a traceback is a problem already shown in plain words (in the
    # chat or the terminal); its details belong in the log file.
    return record.exc_info is None


def current_log_file() -> Path | None:
    """The log file being written now, or None."""
    return _active


@contextmanager
def log_file(data_dir: str | os.PathLike[str], *, debug: bool = False) -> Iterator[Path | None]:
    """Write Neon's log to ``<data_dir>/neon.log`` until the ``with`` block ends.

    Yields the path, or None when the file cannot be written (Neon works the
    same without it). Errors in background threads are logged there too.
    """
    global _active
    path = Path(data_dir) / LOG_FILE_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=MAX_LOG_BYTES, backupCount=1, encoding="utf-8", delay=True
        )
    except OSError as exc:
        log.warning("Could not write the log file %s: %s", path, exc)
        yield None
        return
    handler.setLevel(logging.DEBUG if debug else logging.INFO)
    handler.setFormatter(logging.Formatter(FILE_FORMAT))
    previous_level = log.level
    previous_hook = threading.excepthook
    previous_active = _active
    log.addHandler(handler)
    if log.getEffectiveLevel() > handler.level:
        log.setLevel(handler.level)
    threading.excepthook = _log_thread_exception
    _active = path
    try:
        from neon import __version__

        log.info(
            "NEON %s started: Python %s on %s (%s)",
            __version__,
            platform.python_version(),
            platform.platform(),
            sys.executable,
        )
        yield path
    finally:
        _active = previous_active
        if threading.excepthook is _log_thread_exception:
            threading.excepthook = previous_hook
        log.removeHandler(handler)
        log.setLevel(previous_level)
        handler.close()


def _log_thread_exception(args: threading.ExceptHookArgs) -> None:
    """Log an error that escaped a background thread instead of losing it."""
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else "a background thread"
    log.error(
        "Unexpected error in %s", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback)  # type: ignore[arg-type]
    )


def where(path: Path | None, project_root: Path | None = None) -> str:
    """How to point at the log file in a message: ``data\\neon.log`` when it is in the NEON folder."""
    if path is None:
        return ""
    root = project_root if project_root is not None else Path(__file__).resolve().parents[1]
    try:
        relative = path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return str(path)
    separator = "\\" if sys.platform == "win32" else "/"
    return separator.join(relative.parts)


def details_hint(path: Path | None, project_root: Path | None = None) -> str:
    """The sentence added to an error message so the details can be sent along."""
    shown = where(path, project_root)
    return f"Details are saved in {shown}." if shown else ""
