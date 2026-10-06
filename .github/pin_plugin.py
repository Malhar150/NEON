"""Probe plugin: give Tcl stable standard handles before the first window test."""
import os
import sys

import pytest


def _pin():
    import ctypes
    import msvcrt
    import tkinter

    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    kernel32.GetStdHandle.argtypes = [ctypes.c_uint32]
    kernel32.SetStdHandle.restype = ctypes.c_int
    kernel32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    kinds = (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4)  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
    files = [open(os.devnull, "rb"), open(os.devnull, "wb"), open(os.devnull, "wb")]
    previous = [kernel32.GetStdHandle(kind) for kind in kinds]
    try:
        for kind, handle in zip(kinds, files):
            kernel32.SetStdHandle(kind, msvcrt.get_osfhandle(handle.fileno()))
        tkinter.Tcl().eval("chan names")
    finally:
        for kind, handle in zip(kinds, previous):
            kernel32.SetStdHandle(kind, handle)
    return files


@pytest.fixture(scope="session", autouse=True)
def _pinned():
    files = _pin() if sys.platform == "win32" else []
    yield
    for handle in files:
        handle.close()
