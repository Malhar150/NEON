"""Language-model providers: the interface, Ollama, and an offline mock."""

from __future__ import annotations

from neon.config import ConfigError, Settings
from neon.llm.base import (
    LLMConnectionError,
    LLMError,
    LLMProvider,
    LLMResponse,
    Message,
    Notice,
    ToolCall,
    ToolSchema,
)
from neon.llm.mock import MockProvider
from neon.llm.ollama import OllamaProvider

__all__ = [
    "LLMConnectionError",
    "LLMError",
    "LLMProvider",
    "LLMResponse",
    "Message",
    "MockProvider",
    "Notice",
    "OllamaProvider",
    "ToolCall",
    "ToolSchema",
    "create_provider",
]


def create_provider(settings: Settings) -> LLMProvider:
    """Build the provider selected by ``NEON_PROVIDER``."""
    if settings.provider == "mock":
        return MockProvider()
    if settings.provider == "ollama":
        return OllamaProvider(
            model=settings.model,
            host=settings.ollama_host,
            timeout=settings.request_timeout,
        )
    raise ConfigError(f"unknown provider {settings.provider!r}")
