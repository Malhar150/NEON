"""Configuration loading for NEON.

Settings are resolved in this order (first match wins):

1. explicit ``overrides`` (for example command-line flags),
2. real environment variables,
3. the ``.env`` file,
4. the built-in defaults below.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from dotenv import dotenv_values

PROVIDERS = ("ollama", "claude", "mock")

DEFAULT_PROVIDER = "ollama"
DEFAULT_MODEL = "llama3.2"
# 127.0.0.1 rather than "localhost": on Windows, "localhost" may try IPv6 first,
# which adds a noticeable delay when Ollama only listens on IPv4.
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_DATA_DIR = "data"
DEFAULT_MAX_STEPS = 6
DEFAULT_TIMEOUT = 120.0
OLLAMA_DEFAULT_PORT = 11434
DEFAULT_CLAUDE_MODEL = "claude-haiku-5-5"
DEFAULT_CLAUDE_MAX_TOKENS = 1024


class ConfigError(ValueError):
    """An invalid configuration value. The message is meant for the user."""


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Neon."""

    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    ollama_host: str = DEFAULT_OLLAMA_HOST
    data_dir: Path = Path(DEFAULT_DATA_DIR)
    max_steps: int = DEFAULT_MAX_STEPS
    request_timeout: float = DEFAULT_TIMEOUT
    claude_model: str = DEFAULT_CLAUDE_MODEL
    claude_max_tokens: int = DEFAULT_CLAUDE_MAX_TOKENS
    # repr=False so the key never shows up in logs or tracebacks.
    anthropic_api_key: str | None = field(default=None, repr=False)

    @property
    def history_file(self) -> Path:
        """Where the conversation history is stored."""
        return self.data_dir / "history.json"

    @property
    def active_model(self) -> str:
        """The model name used by the selected provider."""
        return self.claude_model if self.provider == "claude" else self.model


def load_settings(
    env_file: str | os.PathLike[str] | None = ".env",
    *,
    environ: Mapping[str, str] | None = None,
    overrides: Mapping[str, str | None] | None = None,
    base_dir: str | os.PathLike[str] | None = None,
) -> Settings:
    """Build :class:`Settings` from a ``.env`` file, the environment and overrides.

    ``env_file`` may point to a file that does not exist; it is then ignored.
    ``environ`` defaults to ``os.environ``. A relative ``NEON_DATA_DIR`` is
    resolved against ``base_dir``, which defaults to the folder of ``env_file``.
    Raises :class:`ConfigError` with a readable message for invalid values.
    """
    env_path = Path(env_file) if env_file else None
    file_values: dict[str, str] = {}
    if env_path is not None and env_path.is_file():
        try:
            # utf-8-sig tolerates the byte-order mark that Windows Notepad may add.
            raw = dotenv_values(env_path, encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"could not read {env_path}: {exc}") from exc
        file_values = {key: value for key, value in raw.items() if value is not None}

    merged: dict[str, str] = dict(file_values)
    merged.update(os.environ if environ is None else environ)
    if overrides:
        merged.update({key: value for key, value in overrides.items() if value is not None})

    def get(key: str) -> str | None:
        value = merged.get(key)
        if value is None or not str(value).strip():
            return None
        return str(value).strip()

    provider = (get("NEON_PROVIDER") or DEFAULT_PROVIDER).lower()
    if provider not in PROVIDERS:
        raise ConfigError(
            f"NEON_PROVIDER must be one of: {', '.join(PROVIDERS)} (got {provider!r})"
        )

    if base_dir is not None:
        base = Path(base_dir)
    elif env_path is not None:
        base = env_path.parent
    else:
        base = Path.cwd()
    data_dir = Path(get("NEON_DATA_DIR") or DEFAULT_DATA_DIR).expanduser()
    if not data_dir.is_absolute():
        data_dir = base.resolve() / data_dir

    return Settings(
        provider=provider,
        model=get("NEON_MODEL") or DEFAULT_MODEL,
        ollama_host=normalize_ollama_host(get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST),
        data_dir=data_dir,
        max_steps=_parse_int("NEON_MAX_STEPS", get("NEON_MAX_STEPS"), DEFAULT_MAX_STEPS, 1, 50),
        request_timeout=_parse_float("OLLAMA_TIMEOUT", get("OLLAMA_TIMEOUT"), DEFAULT_TIMEOUT),
        claude_model=get("CLAUDE_MODEL") or DEFAULT_CLAUDE_MODEL,
        claude_max_tokens=_parse_int(
            "CLAUDE_MAX_TOKENS", get("CLAUDE_MAX_TOKENS"), DEFAULT_CLAUDE_MAX_TOKENS, 16, 64000
        ),
        anthropic_api_key=get("ANTHROPIC_API_KEY"),
    )


def normalize_ollama_host(value: str) -> str:
    """Turn the forms people use for ``OLLAMA_HOST`` into a full base URL.

    Accepts ``http://host:port``, ``host:port``, ``host`` and ``0.0.0.0`` (the
    Ollama *server* bind address, which clients cannot always connect to).
    """
    raw = value.strip()
    if not raw:
        return DEFAULT_OLLAMA_HOST
    has_scheme = "://" in raw
    if not has_scheme:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ConfigError(f"OLLAMA_HOST is not a valid address: {value!r}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(
            f"OLLAMA_HOST must look like http://127.0.0.1:11434 (got {value!r})"
        )
    hostname = parts.hostname
    if hostname in ("0.0.0.0", "::"):
        hostname = "127.0.0.1"
    if port is None and not has_scheme:
        port = OLLAMA_DEFAULT_PORT
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        netloc += f":{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def _parse_int(key: str, value: str | None, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ConfigError(f"{key} must be a whole number (got {value!r})") from None
    if not minimum <= number <= maximum:
        raise ConfigError(f"{key} must be between {minimum} and {maximum} (got {number})")
    return number


def _parse_float(key: str, value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number of seconds (got {value!r})") from None
    if not number > 0 or number == float("inf"):
        raise ConfigError(f"{key} must be greater than 0 (got {value!r})")
    return number
