"""Advice on the model size: a computer with plenty of memory can run a bigger, smarter model.

Neon's default model (qwen3:4b) runs on most computers. With 16 GB of memory
or more, qwen3:8b also fits and gives noticeably better answers, so Neon
suggests it at startup and in ``python cli.py --voice-check``. It never
changes the model by itself: the user decides.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys

from neon.config import DEFAULT_MODEL

log = logging.getLogger(__name__)

BIGGER_MODEL = "qwen3:8b"
#: Computers sold with 16 GB report a little less (some is kept for the graphics chip), so 15 GB counts.
MIN_GB_FOR_BIGGER_MODEL = 15.0
_GB = 1024**3


def total_ram_gb() -> float | None:
    """The computer's total memory in GB, or None when it can't be found out. Tests replace this."""
    try:
        if sys.platform == "win32":
            return _windows_total_bytes() / _GB
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return pages * page_size / _GB
    except (OSError, ValueError, AttributeError) as exc:
        log.debug("Could not read the memory size: %s", exc)
    return None


if sys.platform == "win32":

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [  # the layout of Windows' MEMORYSTATUSEX
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    def _windows_total_bytes() -> float:
        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed")
        return float(status.ullTotalPhys)

else:

    def _windows_total_bytes() -> float:
        raise OSError("not Windows")


def bigger_model_tip(model: str, installed: set[str], ram_gb: float | None) -> str | None:
    """A tip to use qwen3:8b when Neon runs qwen3:4b on a computer with 16 GB or more, else None."""
    if ram_gb is None or ram_gb < MIN_GB_FOR_BIGGER_MODEL:
        return None
    if model.strip().lower() != DEFAULT_MODEL:
        return None  # the user picked another model: leave it alone
    memory = f"{round(ram_gb)} GB"
    if BIGGER_MODEL in installed:
        return (
            f"Your computer has {memory} of memory and {BIGGER_MODEL} is already downloaded. "
            f"For better answers, put NEON_MODEL={BIGGER_MODEL} in .env and start Neon again."
        )
    return (
        f"Your computer has {memory} of memory, enough for a bigger model that gives better answers. "
        f"To use it, run: ollama pull {BIGGER_MODEL} and then put NEON_MODEL={BIGGER_MODEL} in .env."
    )
