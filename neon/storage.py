"""Small JSON persistence helpers shared by the notes skill and the memory."""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_REPLACE_RETRIES = 5


def atomic_write_json(path: str | os.PathLike[str], data: Any) -> None:
    """Write ``data`` as JSON so that ``path`` is never left half-written.

    The JSON goes to a temporary file in the same folder first, is flushed to
    disk, and then replaces the target in a single ``os.replace`` call.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Serialize before touching the disk so a bad value can never truncate the file.
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _replace(source: str, target: Path) -> None:
    # On Windows, os.replace can fail briefly while another program (an antivirus
    # scanner, a sync client) has the target open. Retry a few times before giving up.
    for attempt in range(_REPLACE_RETRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_RETRIES - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def read_json(path: str | os.PathLike[str], default: Any) -> Any:
    """Read JSON from ``path``.

    Returns a copy of ``default`` when the file does not exist. A corrupt file
    is renamed to ``<name>.corrupt-<timestamp>`` (so nothing is lost) and
    ``default`` is returned.
    """
    source = Path(path)
    try:
        raw = source.read_bytes()
    except FileNotFoundError:
        return copy.deepcopy(default)
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        backup = quarantine(source)
        if backup is not None:
            log.warning("%s was not valid JSON; moved it to %s and started fresh.", source, backup)
        else:
            log.warning("%s was not valid JSON and could not be moved aside.", source)
        return copy.deepcopy(default)


def quarantine(path: Path) -> Path | None:
    """Move a damaged file out of the way. Returns the new path, or None on failure."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.corrupt-{stamp}-{counter}")
        counter += 1
    try:
        os.replace(path, backup)
    except OSError:
        return None
    return backup
