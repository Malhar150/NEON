"""Conversation history, persisted to a JSON file."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from neon.storage import atomic_write_json, read_json

ROLES = ("user", "assistant", "tool")
DEFAULT_MAX_MESSAGES = 200


class ConversationMemory:
    """The running conversation: user, assistant and tool messages.

    With a ``path`` the history is loaded on creation and written by
    :meth:`save` (atomically). Without one it lives only in memory. At most
    ``max_messages`` are kept; the oldest are dropped first, always cutting at
    the start of a user turn so tool results never lose their tool call.
    """

    def __init__(
        self,
        path: str | os.PathLike[str] | None = None,
        *,
        max_messages: int = DEFAULT_MAX_MESSAGES,
    ) -> None:
        if max_messages < 2:
            raise ValueError("max_messages must be at least 2")
        self.path = Path(path) if path is not None else None
        self.max_messages = max_messages
        self._messages: list[dict[str, Any]] = []
        if self.path is not None:
            self.load()

    # -- access -------------------------------------------------------------

    @property
    def messages(self) -> list[dict[str, Any]]:
        """A copy of the stored messages, oldest first."""
        return copy.deepcopy(self._messages)

    def __len__(self) -> int:
        return len(self._messages)

    # -- changes ------------------------------------------------------------

    def add(self, message: dict[str, Any]) -> None:
        """Append a message. Raises ``ValueError`` for an invalid message."""
        cleaned = _clean(message)
        if cleaned is None:
            raise ValueError(f"not a valid conversation message: {message!r}")
        self._messages.append(cleaned)

    def truncate(self, length: int) -> None:
        """Drop every message after the first ``length`` (used to undo a failed turn)."""
        del self._messages[max(0, length):]

    def clear(self) -> None:
        """Forget the whole conversation (and save the empty history)."""
        self._messages.clear()
        self.save()

    # -- persistence --------------------------------------------------------

    def load(self) -> None:
        """Load the history from :attr:`path`; a missing or damaged file means empty."""
        if self.path is None:
            return
        data = read_json(self.path, default={"messages": []})
        raw = data.get("messages") if isinstance(data, dict) else data
        messages = []
        for entry in raw if isinstance(raw, list) else []:
            cleaned = _clean(entry)
            if cleaned is not None:
                messages.append(cleaned)
        self._messages = _trim(messages, self.max_messages)

    def save(self) -> None:
        """Write the history to :attr:`path` (a no-op without a path)."""
        self._messages = _trim(self._messages, self.max_messages)
        if self.path is None:
            return
        atomic_write_json(self.path, {"version": 1, "messages": self._messages})


def _clean(message: Any) -> dict[str, Any] | None:
    """Keep only the fields Neon uses; None if the message is not usable."""
    if not isinstance(message, dict) or message.get("role") not in ROLES:
        return None
    content = message.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        return None
    cleaned: dict[str, Any] = {"role": message["role"], "content": content}
    if message["role"] == "assistant" and isinstance(message.get("tool_calls"), list):
        calls = [call for call in message["tool_calls"] if isinstance(call, dict)]
        if calls:
            cleaned["tool_calls"] = copy.deepcopy(calls)
    if message["role"] == "tool" and isinstance(message.get("tool_name"), str):
        cleaned["tool_name"] = message["tool_name"]
    if message["role"] == "tool" and isinstance(message.get("tool_call_id"), str):
        cleaned["tool_call_id"] = message["tool_call_id"]
    return cleaned


def _trim(messages: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if len(messages) <= limit:
        return messages
    start = len(messages) - limit
    while start < len(messages) and messages[start]["role"] != "user":
        start += 1
    return messages[start:]
