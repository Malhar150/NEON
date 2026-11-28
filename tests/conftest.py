"""Shared fixtures. Tests never touch the network or the real .env file."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from neon.skills.registry import SkillContext, SkillRegistry, discover_skills

ROOT = Path(__file__).resolve().parents[1]
NEON_ENV_VARS = (
    "NEON_PROVIDER",
    "NEON_MODEL",
    "NEON_DATA_DIR",
    "NEON_MAX_STEPS",
    "OLLAMA_HOST",
    "OLLAMA_TIMEOUT",
    "CLAUDE_MODEL",
    "CLAUDE_MAX_TOKENS",
    "ANTHROPIC_API_KEY",
    "NEON_STT_MODEL",
    "NEON_TTS",
    "NEON_TTS_VOICE",
    "NEON_WAKE_WORD",
)
FIXED_NOW = datetime(2026, 10, 4, 18, 30, 15, tzinfo=timezone(timedelta(hours=2)))


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure a developer's own environment cannot change test results."""
    for name in NEON_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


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
