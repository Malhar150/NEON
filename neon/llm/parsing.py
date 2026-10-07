"""Lenient parsing of tool calls that models write as plain text.

Native tool calling is preferred, but small local models often answer with the
call as JSON in the message text instead, for example::

    {"name": "calculator", "arguments": {"expression": "2+2"}}
    {"type": "function", "name": "get_datetime", "parameters": {}}
    <tool_call>{"name": "list_notes", "arguments": {}}</tool_call>
    ```json
    {"tool": "web_search", "args": {"query": "weather"}}
    ```

This module turns those into :class:`ToolCall` objects without mistaking
ordinary JSON in an answer for a tool call.
"""

from __future__ import annotations

import ast
import json
import re
from typing import Any, Iterable

from neon.llm.base import LLMResponse, ToolCall, ToolSchema

_THINK_RE = re.compile(r"<think\s*>.*?(?:</think\s*>|$)", re.DOTALL | re.IGNORECASE)
# A closing tag with no opening one: everything before it was the model thinking.
_THINK_END_RE = re.compile(r"^.*?</think\s*>", re.DOTALL | re.IGNORECASE)
_TOOL_TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.DOTALL | re.IGNORECASE)
_FENCED_RE = re.compile(r"^```[A-Za-z_]*\s*(.*?)\s*```$", re.DOTALL)

_NAME_KEYS = ("name", "tool", "tool_name", "skill", "function")
_ARG_KEYS = ("arguments", "parameters", "args", "input", "params")
_EXTRA_KEYS = {"type", "id"}
_REPLY_KEYS = ("reply", "response", "answer", "message", "content", "text")
_MAX_EMBEDDED_SCAN = 20


def strip_thinking(text: str) -> str:
    """Remove the ``<think>...</think>`` text that thinking models (such as qwen3) may write.

    It is the model talking to itself, so it is never shown or read aloud. A
    block that is never closed runs to the end, and a lone ``</think>`` (its
    opening tag lost) ends a block that started at the beginning.
    """
    cleaned = _THINK_RE.sub("", text or "")
    return _THINK_END_RE.sub("", cleaned, count=1)


def tool_names(tools: Iterable[ToolSchema] | None) -> set[str]:
    """The function names declared in a list of tool schemas."""
    names: set[str] = set()
    for tool in tools or []:
        function = tool.get("function") if isinstance(tool, dict) else None
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            names.add(function["name"])
    return names


def coerce_arguments(raw: Any) -> Any:
    """Normalize tool-call arguments to a dict when possible.

    ``None`` and empty strings become ``{}``; JSON strings are decoded. Anything
    that cannot be turned into a dict is returned unchanged so the skill
    registry can report it as invalid arguments.
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return {}
        try:
            decoded = json.loads(stripped)
        except ValueError:
            return raw
        return decoded if isinstance(decoded, dict) else raw
    return raw


def parse_text_response(text: str, known_tools: set[str] | None = None) -> LLMResponse:
    """Interpret a model's text answer: a tool call written as JSON, or a reply."""
    cleaned = strip_thinking(text).strip()
    if not cleaned:
        return LLMResponse(content="")
    calls = parse_text_tool_calls(cleaned, known_tools)
    if calls:
        return LLMResponse(content="", tool_calls=calls)
    whole = _load_whole(cleaned)
    if isinstance(whole, dict) and len(whole) == 1:
        key, value = next(iter(whole.items()))
        if key in _REPLY_KEYS and isinstance(value, str):
            return LLMResponse(content=value.strip())
    return LLMResponse(content=cleaned)


def parse_text_tool_calls(text: str, known_tools: set[str] | None = None) -> list[ToolCall]:
    """Extract tool calls from free text. Returns an empty list when there are none.

    * ``<tool_call>`` tags and answers that are entirely JSON are accepted for any
      skill name (an unknown name is reported back to the model later).
    * JSON embedded in prose is only accepted when it names a known skill.
    """
    cleaned = strip_thinking(text).strip()
    if not cleaned:
        return []
    known = known_tools or set()

    tagged = _TOOL_TAG_RE.findall(cleaned)
    if tagged:
        calls: list[ToolCall] = []
        for chunk in tagged:
            calls.extend(_calls_from(_load_whole(chunk), known, require_known=False) or [])
        if calls:
            return calls

    whole = _load_whole(cleaned)
    if whole is not None:
        return _calls_from(whole, known, require_known=False) or []

    if known:
        decoder = json.JSONDecoder()
        start = cleaned.find("{")
        scanned = 0
        while start != -1 and scanned < _MAX_EMBEDDED_SCAN:
            scanned += 1
            try:
                obj, _end = decoder.raw_decode(cleaned, start)
            except ValueError:
                pass
            else:
                calls = _calls_from(obj, known, require_known=True)
                if calls:
                    return calls
            start = cleaned.find("{", start + 1)
    return []


def describe_tools_for_prompt(tools: Iterable[ToolSchema]) -> str:
    """Tool instructions for models that do not support native tool calling."""
    lines = ["You can use these tools:"]
    for tool in tools:
        function = tool.get("function", {}) if isinstance(tool, dict) else {}
        name = function.get("name", "?")
        description = function.get("description", "")
        parameters = json.dumps(function.get("parameters", {}), ensure_ascii=False)
        lines.append(f"- {name}: {description} Parameters (JSON schema): {parameters}")
    lines.append("")
    lines.append(
        "To use a tool, reply with ONLY a JSON object and nothing else, exactly like:\n"
        '{"name": "<tool name>", "arguments": {<arguments>}}\n'
        "If no tool is needed, reply to the user in plain text (not JSON)."
    )
    return "\n".join(lines)


def _load_whole(text: str) -> Any:
    """Decode ``text`` if it is (optionally fenced) JSON, else return None."""
    body = text.strip()
    fenced = _FENCED_RE.match(body)
    if fenced:
        body = fenced.group(1).strip()
    if not body or body[0] not in "[{":
        return None
    try:
        return json.loads(body)
    except ValueError:
        pass
    try:
        # Some models print Python-style dicts with single quotes.
        value = ast.literal_eval(body)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None
    return value if isinstance(value, (dict, list)) else None


def _calls_from(obj: Any, known: set[str], *, require_known: bool) -> list[ToolCall] | None:
    """Convert a decoded JSON value into tool calls, or None if it is not one."""
    if isinstance(obj, list):
        if not obj:
            return None
        calls: list[ToolCall] = []
        for item in obj:
            found = _calls_from(item, known, require_known=require_known)
            if not found:
                return None
            calls.extend(found)
        return calls
    if not isinstance(obj, dict):
        return None

    if isinstance(obj.get("tool_calls"), list):
        return _calls_from(obj["tool_calls"], known, require_known=require_known)
    if isinstance(obj.get("function"), dict):
        inner = dict(obj["function"])
        if "id" in obj and "id" not in inner:
            inner["id"] = obj["id"]
        return _calls_from(inner, known, require_known=require_known)

    name_key = next((k for k in _NAME_KEYS if isinstance(obj.get(k), str)), None)
    if name_key is None:
        return None
    name = obj[name_key].strip()
    arg_key = next((k for k in _ARG_KEYS if k in obj), None)
    # Anything besides the name, the arguments, "type" and "id" means this is
    # ordinary data (for example {"name": "Bob", "age": 3}), not a tool call.
    if set(obj) - {name_key, arg_key, *_EXTRA_KEYS}:
        return None
    is_known = name in known
    if arg_key is None and not is_known:
        return None
    if require_known and not is_known:
        return None
    if not name:
        return None
    arguments = coerce_arguments(obj.get(arg_key)) if arg_key else {}
    call_id = obj.get("id") if isinstance(obj.get("id"), str) else None
    return [ToolCall(name=name, arguments=arguments, id=call_id)]
