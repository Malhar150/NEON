"""An offline stand-in for a real language model.

``MockProvider`` has two uses:

* **Tests**: give it a ``script`` of canned responses, or a ``responder``
  function, and inspect ``calls`` to see exactly what the agent sent.
* **Trying Neon without Ollama** (``NEON_PROVIDER=mock``): with no script it
  follows simple keyword rules to pick a skill, then turns the skill's result
  into a reply. It is not intelligent, but it exercises the whole agent loop.
"""

from __future__ import annotations

import copy
import re
from collections import deque
from typing import Callable, Iterable, Union

from neon.llm.base import LLMError, LLMProvider, LLMResponse, Message, ToolCall, ToolSchema
from neon.llm.parsing import tool_names

ScriptItem = Union[LLMResponse, ToolCall, list, str, BaseException]
Responder = Callable[[list[Message], list[ToolSchema]], ScriptItem]

_LIST_NOTES = re.compile(
    r"\b(list|show|read|display|view|see|get|what are)\b.*\bnotes?\b|^\s*(my\s+)?notes\s*\??\s*$",
    re.IGNORECASE,
)
_ADD_NOTE = re.compile(
    r"^\s*(?:please\s+)?(?:add|save|take|make|create|write)\s+(?:a\s+|this\s+|the\s+)?(?:new\s+)?"
    r"note\b\s*(?:(?:that|saying|to)\b|:|-)?\s*(?P<text>.*)$",
    re.IGNORECASE | re.DOTALL,
)
_REMEMBER = re.compile(
    r"^\s*(?:please\s+)?(?:remember|note)\b(?:\s+(?:that|to)\b)?\s*[:\-]?\s*(?P<text>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_SEARCH = re.compile(
    r"^\s*(?:please\s+)?(?:search|look\s*up|google|find)\b(?:\s+(?:the\s+)?(?:web|internet|online))?"
    r"(?:\s+for)?\s*[:\-]?\s*(?P<query>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CALC = re.compile(
    r"(?:calculate|calc|compute|evaluate|solve|what(?:'s|\s+is)|how\s+much\s+is)\s+(?P<expr>.+)",
    re.IGNORECASE | re.DOTALL,
)
_MATH_WORDS = re.compile(
    r"\b(?:sqrt|abs|round|floor|ceil|log|log10|log2|exp|sin|cos|tan|min|max|pi|e|tau)\b"
)
_MATH_CHARS = re.compile(r"^[\d\s.+\-*/^%()×÷]+$")
_TIME = re.compile(r"\b(time|date|day|today|clock|year|month|weekday)\b", re.IGNORECASE)
_GREETING = re.compile(r"^\s*(hi|hello|hey|yo|hiya|good\s+(morning|afternoon|evening))\b", re.IGNORECASE)


class MockProvider(LLMProvider):
    """A deterministic, offline :class:`LLMProvider`."""

    name = "mock"

    def __init__(
        self,
        script: Iterable[ScriptItem] | None = None,
        *,
        responder: Responder | None = None,
        model: str = "rule-based",
    ) -> None:
        self.model = model
        self._script: deque[ScriptItem] | None = deque(script) if script is not None else None
        self._responder = responder
        #: Every request received, as ``(messages, tools)`` deep copies.
        self.calls: list[tuple[list[Message], list[ToolSchema]]] = []

    def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
        tools = list(tools or [])
        self.calls.append((copy.deepcopy(messages), copy.deepcopy(tools)))
        if self._responder is not None:
            return _as_response(self._responder(messages, tools))
        if self._script is not None:
            if not self._script:
                raise LLMError("The mock provider ran out of scripted responses.")
            return _as_response(self._script.popleft())
        return self._rule_based(messages, tools)

    # -- rule-based behaviour ----------------------------------------------

    def _rule_based(self, messages: list[Message], tools: list[ToolSchema]) -> LLMResponse:
        if messages and messages[-1].get("role") == "tool":
            return LLMResponse(content=_summarize_tool_results(messages))
        last_user = messages[-1].get("content", "") if messages and messages[-1].get("role") == "user" else ""
        text = str(last_user).strip()
        available = tool_names(tools)

        routed = _route(text, available)
        if isinstance(routed, ToolCall):
            return LLMResponse(tool_calls=[routed])
        if isinstance(routed, str):
            return LLMResponse(content=routed)
        if _GREETING.match(text):
            return LLMResponse(content="Hello! I'm Neon. " + _capabilities(available))
        return LLMResponse(
            content="I'm running on the offline mock provider, so I only understand simple "
            "requests. " + _capabilities(available)
        )


def _route(text: str, available: set[str]) -> ToolCall | str | None:
    """Pick a skill for ``text``. Returns a call, a direct reply, or None."""
    if "list_notes" in available and _LIST_NOTES.search(text) and not _ADD_NOTE.match(text):
        return ToolCall("list_notes", {})

    if "add_note" in available:
        match = _ADD_NOTE.match(text) or _REMEMBER.match(text)
        if match:
            note = match.group("text").strip()
            if not note:
                return "What should the note say? For example: add note buy milk"
            return ToolCall("add_note", {"text": note})

    if "web_search" in available:
        match = _SEARCH.match(text)
        if match:
            return ToolCall("web_search", {"query": match.group("query").strip().rstrip("?")})

    if "calculator" in available:
        expression = _math_expression(text)
        if expression:
            return ToolCall("calculator", {"expression": expression})

    if "get_datetime" in available and _TIME.search(text):
        return ToolCall("get_datetime", {})
    return None


def _math_expression(text: str) -> str | None:
    candidate = None
    match = _CALC.search(text)
    if match:
        candidate = match.group("expr")
    elif _MATH_CHARS.match(text.strip().rstrip("?=").strip()):
        candidate = text
    if candidate is None:
        return None
    candidate = candidate.strip().rstrip("?!.=").strip()
    if not re.search(r"\d", candidate):
        return None
    if re.search(r"[A-Za-z]", _MATH_WORDS.sub("", candidate)):
        return None
    if candidate == text.strip().rstrip("?!.=").strip() and not re.search(r"[-+*/^%()×÷]", candidate):
        return None  # a bare number is not a calculation
    return candidate


def _summarize_tool_results(messages: list[Message]) -> str:
    results: list[str] = []
    for message in reversed(messages):
        if message.get("role") != "tool":
            break
        results.append(str(message.get("content", "")).strip())
    results.reverse()
    if len(results) == 1 and results[0].startswith("Error:"):
        return "Sorry, that didn't work: " + results[0][len("Error:"):].strip()
    return "\n".join(results) if results else "Done."


def _capabilities(available: set[str]) -> str:
    examples = []
    if "get_datetime" in available:
        examples.append("'what time is it?'")
    if "calculator" in available:
        examples.append("'calculate (2 + 3) * 4'")
    if "add_note" in available:
        examples.append("'add note buy milk'")
    if "list_notes" in available:
        examples.append("'list my notes'")
    if "web_search" in available:
        examples.append("'search for python news'")
    if "get_weather" in available:
        examples.append("'weather in Mumbai'")
    if "get_distance" in available:
        examples.append("'distance between Mumbai and Pune'")
    if "convert_units" in available:
        examples.append("'convert 5 km to miles'")
    if "convert_currency" in available:
        examples.append("'100 usd to inr'")
    if "wikipedia" in available:
        examples.append("'capital of France'")
    if "set_reminder" in available:
        examples.append("'remind me in 10 minutes to stretch'")
    if "set_timer" in available:
        examples.append("'set a timer for 5 minutes'")
    if "open_app" in available:
        examples.append("'open notepad'")
    if "volume" in available:
        examples.append("'volume up'")
    if not examples:
        return "No skills are available right now."
    return "Try: " + ", ".join(examples) + "."


def _as_response(item: ScriptItem) -> LLMResponse:
    if isinstance(item, BaseException):
        raise item
    if isinstance(item, LLMResponse):
        return item
    if isinstance(item, ToolCall):
        return LLMResponse(tool_calls=[item])
    if isinstance(item, list):
        return LLMResponse(tool_calls=list(item))
    if isinstance(item, str):
        return LLMResponse(content=item)
    raise TypeError(f"MockProvider cannot use {type(item).__name__} as a response")
