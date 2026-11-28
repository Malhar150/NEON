"""Claude backend using the Anthropic Messages API with native tool use.

Neon keeps its conversation in the Ollama message shape (see ``neon.llm.base``).
This module converts that history to the Messages API format on every call:

* ``system`` messages become the top-level ``system`` field,
* an assistant message with ``tool_calls`` becomes ``text`` + ``tool_use`` blocks,
* ``tool`` messages become ``tool_result`` blocks inside a ``user`` message,
* consecutive messages with the same role are merged, as the API expects.

Only ``httpx`` is needed; the official SDK is not required.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from neon.config import DEFAULT_CLAUDE_MAX_TOKENS, DEFAULT_CLAUDE_MODEL, DEFAULT_TIMEOUT
from neon.llm.base import (
    LLMConnectionError,
    LLMError,
    LLMProvider,
    LLMResponse,
    Message,
    ToolCall,
    ToolSchema,
)
from neon.llm.parsing import coerce_arguments

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
_CONNECT_TIMEOUT = 10.0
_HEALTH_TIMEOUT = 8.0
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
NO_KEY_MESSAGE = (
    "No Claude API key found. Get one at https://console.anthropic.com, then put "
    "ANTHROPIC_API_KEY=sk-ant-... in your .env file (or set NEON_PROVIDER=ollama)."
)


class ClaudeProvider(LLMProvider):
    """Chat with a Claude model through the Anthropic Messages API."""

    name = "claude"

    def __init__(
        self,
        api_key: str | None,
        model: str = DEFAULT_CLAUDE_MODEL,
        *,
        max_tokens: int = DEFAULT_CLAUDE_MAX_TOKENS,
        timeout: float = DEFAULT_TIMEOUT,
        base_url: str = API_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip() or None
        self.model = model
        self.max_tokens = max_tokens
        self.timeout = timeout
        headers = {"anthropic-version": API_VERSION, "content-type": "application/json"}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout, connect=_CONNECT_TIMEOUT),
            headers=headers,
            transport=transport,
        )

    # -- public API ---------------------------------------------------------

    def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
        if not self.api_key:
            raise LLMError(NO_KEY_MESSAGE)
        system, converted = to_claude_messages(messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": converted,
        }
        if system:
            payload["system"] = system
        claude_tools = to_claude_tools(tools or [])
        if claude_tools:
            payload["tools"] = claude_tools
        return parse_claude_response(self._post("/v1/messages", payload))

    def health_check(self) -> list[str]:
        if not self.api_key:
            return [NO_KEY_MESSAGE]
        try:
            # Listing models is free and proves that the key works.
            response = self._client.get("/v1/models", params={"limit": 1}, timeout=_HEALTH_TIMEOUT)
        except httpx.HTTPError:
            return ["Can't reach the Claude API right now. Check your internet connection."]
        if response.status_code in (401, 403):
            return ["Your ANTHROPIC_API_KEY was rejected. Check that it is copied correctly."]
        if response.status_code != 200:
            return [f"The Claude API answered with HTTP {response.status_code}: {_error_detail(response)}"]
        return []

    def close(self) -> None:
        self._client.close()

    # -- HTTP ---------------------------------------------------------------

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(path, json=payload)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise LLMConnectionError(
                "Can't reach the Claude API. Check your internet connection."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"Claude did not answer within {self.timeout:g} seconds. Please try again."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMConnectionError(f"Could not talk to the Claude API: {exc}") from exc

        if response.status_code != 200:
            raise LLMError(_status_message(response))
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError("The Claude API sent a reply that is not valid JSON.") from exc
        if not isinstance(data, dict):
            raise LLMError("The Claude API sent an unexpected reply.")
        return data


# -- conversion -------------------------------------------------------------


def to_claude_tools(tools: list[ToolSchema]) -> list[dict[str, Any]]:
    """OpenAI/Ollama-style function schemas -> Messages API tool definitions."""
    converted = []
    for tool in tools:
        function = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(function, dict) or not function.get("name"):
            continue
        schema = function.get("parameters") or {"type": "object", "properties": {}}
        converted.append(
            {
                "name": str(function["name"]),
                "description": str(function.get("description") or ""),
                "input_schema": schema,
            }
        )
    return converted


def to_claude_messages(messages: list[Message]) -> tuple[str, list[dict[str, Any]]]:
    """Convert Neon's history to ``(system, messages)`` for the Messages API.

    Every ``tool_use`` gets a ``tool_result`` (an error note is added if the
    result is missing), tool results without a matching call become plain
    text, and the list always starts with a user message.
    """
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []  # (tool_use id, tool name) still waiting for results
    counter = 0

    def append(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    def flush_pending() -> None:
        # The API requires a result for every tool_use, right after it.
        if pending:
            append(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": "No result was recorded for this call.",
                        "is_error": True,
                    }
                    for call_id, _ in pending
                ],
            )
            pending.clear()

    for message in messages:
        role = message.get("role", "user")
        content = str(message.get("content") or "")
        if role == "system":
            if content.strip():
                system_parts.append(content.strip())
            continue
        if role == "tool":
            result = {"type": "tool_result", "content": content or "(empty result)"}
            match = _take_pending(pending, message)
            if match is None:
                tool = message.get("tool_name") or "tool"
                append("user", [{"type": "text", "text": f"[Result from {tool}]\n{content}"}])
                continue
            result["tool_use_id"] = match
            if content.startswith("Error:"):
                result["is_error"] = True
            append("user", [result])
            continue

        flush_pending()
        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if content.strip():
                blocks.append({"type": "text", "text": content})
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else None
                if not isinstance(function, dict) or not function.get("name"):
                    continue
                counter += 1
                call_id = call.get("id")
                if not isinstance(call_id, str) or not _ID_RE.match(call_id):
                    call_id = f"toolu_neon_{counter}"
                arguments = function.get("arguments")
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call_id,
                        "name": str(function["name"]),
                        "input": arguments if isinstance(arguments, dict) else {},
                    }
                )
                pending.append((call_id, str(function["name"])))
            append("assistant", blocks)
        else:
            if content.strip():
                append("user", [{"type": "text", "text": content}])
    flush_pending()

    while out and out[0]["role"] != "user":
        out.pop(0)
    return "\n\n".join(system_parts), out


def _take_pending(pending: list[tuple[str, str]], message: Message) -> str | None:
    """Find the tool_use id a tool message answers: by id, then by name, then in order."""
    if not pending:
        return None
    wanted_id = message.get("tool_call_id")
    wanted_name = message.get("tool_name")
    for index, (call_id, name) in enumerate(pending):
        if wanted_id and call_id == wanted_id:
            return pending.pop(index)[0]
    for index, (call_id, name) in enumerate(pending):
        if wanted_name and name == wanted_name:
            return pending.pop(index)[0]
    return pending.pop(0)[0]


def parse_claude_response(data: dict[str, Any]) -> LLMResponse:
    """Messages API reply -> :class:`LLMResponse`."""
    if data.get("type") == "error":
        error = data.get("error") or {}
        raise LLMError(f"Claude API error: {error.get('message') or 'unknown error'}")
    blocks = data.get("content")
    if not isinstance(blocks, list):
        raise LLMError("The Claude API sent an unexpected reply (no content).")
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            texts.append(str(block.get("text") or ""))
        elif block.get("type") == "tool_use":
            calls.append(
                ToolCall(
                    name=str(block.get("name") or "").strip(),
                    arguments=coerce_arguments(block.get("input")),
                    id=block.get("id") if isinstance(block.get("id"), str) else None,
                )
            )
    content = "\n".join(text for text in texts if text.strip()).strip()
    if not calls and not content and data.get("stop_reason") == "max_tokens":
        content = "(My answer was cut off. Raise CLAUDE_MAX_TOKENS in .env for longer replies.)"
    return LLMResponse(content=content, tool_calls=calls)


def _status_message(response: httpx.Response) -> str:
    detail = _error_detail(response)
    status = response.status_code
    lowered = detail.lower()
    if status == 401:
        return "Claude rejected the API key. Check ANTHROPIC_API_KEY in your .env file."
    if status == 403:
        return f"Claude refused the request (permission denied): {detail}"
    if status == 404 and "model" in lowered:
        return f"Claude doesn't know that model ({detail}). Check CLAUDE_MODEL in your .env file."
    if status == 400 and ("credit" in lowered or "billing" in lowered):
        return "Your Claude API account is out of credit. Add credit at console.anthropic.com."
    if status == 429:
        return "Too many requests to Claude right now (rate limit). Wait a moment and try again."
    if status in (500, 502, 503, 529):
        return "Claude is overloaded or having trouble right now. Please try again in a bit."
    return f"The Claude API returned an error (HTTP {status}): {detail}"


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
    text = response.text.strip()
    return text[:200] if text else (response.reason_phrase or "unknown error")
