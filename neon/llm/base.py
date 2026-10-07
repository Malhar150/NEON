"""The provider interface every language-model backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

# Chat messages use the Ollama /api/chat shape:
#   {"role": "system" | "user" | "assistant" | "tool", "content": str,
#    "tool_calls": [{"function": {"name": str, "arguments": dict}}],   # assistant only
#    "tool_name": str}                                                  # tool only
Message = dict[str, Any]

# Tool (skill) schemas use the OpenAI/Ollama function format:
#   {"type": "function", "function": {"name": ..., "description": ..., "parameters": {...}}}
ToolSchema = dict[str, Any]


@dataclass
class ToolCall:
    """A request from the model to run a skill."""

    name: str
    # Normally a dict. Anything else (for example an unparseable string) is kept
    # as-is so the skill registry can report it back to the model as bad arguments.
    arguments: Any = field(default_factory=dict)
    id: str | None = None

    def to_message(self) -> dict[str, Any]:
        """The entry for an assistant message's ``tool_calls`` list."""
        arguments = self.arguments if isinstance(self.arguments, dict) else {}
        entry: dict[str, Any] = {"function": {"name": self.name, "arguments": arguments}}
        if self.id:
            entry["id"] = self.id
        return entry


@dataclass
class LLMResponse:
    """One model turn: either text for the user, or skill calls (or both)."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMError(Exception):
    """A provider failure. ``str(error)`` is a message suitable for the user."""


class LLMConnectionError(LLMError):
    """The model backend could not be reached at all."""


class Notice(str):
    """A :meth:`LLMProvider.health_check` line that is a tip, not a problem: Neon works as it is.

    It is still a ``str``; the terminal prints it as a note and the window shows it in
    grey rather than red. For example: "qwen3:4b isn't downloaded yet, so Neon is
    using llama3.2 for now."
    """

    __slots__ = ()


class LLMProvider(ABC):
    """Base class for language-model backends."""

    name: str = "provider"
    model: str = ""

    @abstractmethod
    def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
        """Send the conversation (and the available tools) and return the model's turn.

        Implementations raise :class:`LLMError` with a readable message on failure.
        """

    def health_check(self) -> list[str]:
        """Return human-readable warnings about the backend (empty when all is well).

        A :class:`Notice` in the list is a tip rather than a problem.
        """
        return []

    def describe(self) -> str:
        return f"{self.name} ({self.model})" if self.model else self.name

    def close(self) -> None:
        """Release any resources (HTTP connections and so on)."""
