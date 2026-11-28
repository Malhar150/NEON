from __future__ import annotations

from pathlib import Path

import pytest

from neon.config import (
    DEFAULT_MODEL,
    DEFAULT_OLLAMA_HOST,
    ConfigError,
    Settings,
    load_settings,
    normalize_ollama_host,
)
from tests.conftest import ROOT


def write_env(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_when_env_file_is_missing(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "missing.env", environ={})
    assert settings.provider == "ollama"
    assert settings.model == DEFAULT_MODEL
    assert settings.ollama_host == DEFAULT_OLLAMA_HOST
    assert settings.data_dir == tmp_path.resolve() / "data"
    assert settings.history_file == tmp_path.resolve() / "data" / "history.json"
    assert settings.max_steps == 6
    assert settings.request_timeout == 120.0


def test_reads_values_from_env_file(tmp_path: Path) -> None:
    env = write_env(
        tmp_path,
        "# comment\n"
        "NEON_PROVIDER=mock\n"
        'NEON_MODEL="qwen3:4b"\n'
        "OLLAMA_HOST=http://192.168.1.5:11434\n"
        "NEON_DATA_DIR=store\n"
        "NEON_MAX_STEPS=3\n"
        "OLLAMA_TIMEOUT=30\n",
    )
    settings = load_settings(env, environ={})
    assert settings == Settings(
        provider="mock",
        model="qwen3:4b",
        ollama_host="http://192.168.1.5:11434",
        data_dir=tmp_path.resolve() / "store",
        max_steps=3,
        request_timeout=30.0,
    )


def test_environment_overrides_env_file(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=ollama\nNEON_MODEL=llama3.2\n")
    settings = load_settings(env, environ={"NEON_PROVIDER": "mock"})
    assert settings.provider == "mock"
    assert settings.model == "llama3.2"


def test_os_environ_is_used_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEON_MODEL", "from-environment")
    assert load_settings(tmp_path / "missing.env").model == "from-environment"


def test_overrides_beat_everything(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=ollama\n")
    settings = load_settings(
        env,
        environ={"NEON_PROVIDER": "ollama"},
        overrides={"NEON_PROVIDER": "mock", "NEON_MODEL": None},
    )
    assert settings.provider == "mock"
    assert settings.model == DEFAULT_MODEL


def test_blank_values_fall_back_to_defaults(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=\nNEON_MODEL=   \nOLLAMA_HOST=\nNEON_MAX_STEPS=\n")
    settings = load_settings(env, environ={})
    assert settings.provider == "ollama"
    assert settings.model == DEFAULT_MODEL
    assert settings.ollama_host == DEFAULT_OLLAMA_HOST
    assert settings.max_steps == 6


def test_provider_is_case_insensitive(tmp_path: Path) -> None:
    assert load_settings(None, environ={"NEON_PROVIDER": " MOCK "}).provider == "mock"


def test_env_file_with_utf8_bom(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes(b"\xef\xbb\xbfNEON_PROVIDER=mock\r\nNEON_MODEL=llama3.2\r\n")
    settings = load_settings(path, environ={})
    assert settings.provider == "mock"
    assert settings.model == "llama3.2"


def test_absolute_data_dir_is_kept(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    settings = load_settings(None, environ={"NEON_DATA_DIR": str(target)})
    assert settings.data_dir == target


def test_relative_data_dir_uses_base_dir(tmp_path: Path) -> None:
    settings = load_settings(None, environ={"NEON_DATA_DIR": "d"}, base_dir=tmp_path)
    assert settings.data_dir == tmp_path.resolve() / "d"


def test_invalid_provider_is_a_clear_error() -> None:
    with pytest.raises(ConfigError, match="ollama, claude, mock"):
        load_settings(None, environ={"NEON_PROVIDER": "openai"})


@pytest.mark.parametrize("value", ["0", "-2", "abc", "51", "2.5"])
def test_invalid_max_steps(value: str) -> None:
    with pytest.raises(ConfigError, match="NEON_MAX_STEPS"):
        load_settings(None, environ={"NEON_MAX_STEPS": value})


@pytest.mark.parametrize("value", ["0", "-1", "soon", "inf", "nan"])
def test_invalid_timeout(value: str) -> None:
    with pytest.raises(ConfigError, match="OLLAMA_TIMEOUT"):
        load_settings(None, environ={"OLLAMA_TIMEOUT": value})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://localhost:11434", "http://localhost:11434"),
        ("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
        ("localhost:11434", "http://localhost:11434"),
        ("127.0.0.1", "http://127.0.0.1:11434"),
        ("0.0.0.0", "http://127.0.0.1:11434"),
        ("0.0.0.0:8080", "http://127.0.0.1:8080"),
        ("https://ollama.example.com/", "https://ollama.example.com"),
        ("http://example.com/ollama/", "http://example.com/ollama"),
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("", DEFAULT_OLLAMA_HOST),
    ],
)
def test_normalize_ollama_host(raw: str, expected: str) -> None:
    assert normalize_ollama_host(raw) == expected


@pytest.mark.parametrize("raw", ["ftp://example.com", "http://host:notaport", "http://"])
def test_invalid_ollama_host(raw: str) -> None:
    with pytest.raises(ConfigError, match="OLLAMA_HOST"):
        normalize_ollama_host(raw)


def test_env_example_is_valid_and_complete() -> None:
    example = ROOT / ".env.example"
    settings = load_settings(example, environ={})
    assert settings.provider == "ollama"
    text = example.read_text(encoding="utf-8")
    for key in ("NEON_PROVIDER", "NEON_MODEL", "OLLAMA_HOST", "OLLAMA_TIMEOUT", "NEON_DATA_DIR", "NEON_MAX_STEPS"):
        assert f"{key}=" in text


def test_gitignore_keeps_secrets_and_data_out_of_git() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines
    assert "!.env.example" in lines
    assert "data/" in lines
