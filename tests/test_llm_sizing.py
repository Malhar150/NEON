"""The tip to use qwen3:8b on a computer with 16 GB of memory or more."""

from __future__ import annotations

import sys

import pytest

from neon.llm import sizing

#: The real function (conftest.py makes the memory size unknown in every test).
REAL_TOTAL_RAM_GB = sizing.total_ram_gb


def test_suggests_the_bigger_model_on_16_gb() -> None:
    tip = sizing.bigger_model_tip("qwen3:4b", {"qwen3:4b"}, 15.7)
    assert tip == (
        "Your computer has 16 GB of memory, enough for a bigger model that gives better answers. "
        "To use it, run: ollama pull qwen3:8b and then put NEON_MODEL=qwen3:8b in .env."
    )


def test_when_the_bigger_model_is_already_downloaded() -> None:
    tip = sizing.bigger_model_tip("qwen3:4b", {"qwen3:4b", "qwen3:8b"}, 32.0)
    assert tip == (
        "Your computer has 32 GB of memory and qwen3:8b is already downloaded. "
        "For better answers, put NEON_MODEL=qwen3:8b in .env and start Neon again."
    )


@pytest.mark.parametrize(
    ("model", "ram"),
    [("qwen3:4b", 8.0), ("qwen3:4b", 14.9), ("qwen3:4b", None), ("qwen3:8b", 32.0), ("llama3.2", 32.0)],
)
def test_no_tip(model: str, ram: float | None) -> None:
    assert sizing.bigger_model_tip(model, {"qwen3:4b", "llama3.2:latest"}, ram) is None


def test_the_default_model_is_unchanged() -> None:
    from neon.config import DEFAULT_MODEL

    assert DEFAULT_MODEL == "qwen3:4b"


def test_this_computer_reports_its_memory() -> None:
    found = REAL_TOTAL_RAM_GB()
    if sys.platform in ("win32", "linux"):
        assert found is not None
    if found is not None:
        assert 0.1 < found < 100_000


def test_memory_size_failures_give_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(name: str) -> int:
        raise ValueError(name)

    monkeypatch.setattr(sizing.sys, "platform", "linux")
    monkeypatch.setattr(sizing.os, "sysconf", broken, raising=False)
    assert REAL_TOTAL_RAM_GB() is None
