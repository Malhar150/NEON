"""Ollama backend using the /api/chat endpoint with native tool calling."""

from __future__ import annotations

import ipaddress
import json
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from neon.config import DEFAULT_MODEL, DEFAULT_OLLAMA_HOST, DEFAULT_TIMEOUT, FALLBACK_MODEL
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
from neon.llm import sizing
from neon.llm.parsing import (
    coerce_arguments,
    describe_tools_for_prompt,
    parse_text_response,
    strip_thinking,
    tool_names,
)

log = logging.getLogger(__name__)

_CONNECT_TIMEOUT = 5.0
_HEALTH_TIMEOUT = 5.0


class _ToolsNotSupported(Exception):
    """The selected model does not accept the ``tools`` field."""


class _ThinkNotSupported(Exception):
    """This Ollama (or this model) does not accept the ``think`` field."""


@dataclass(frozen=True)
class ModelCheck:
    """Whether Ollama is running and has the model, in plain words."""

    #: What is wrong, as one sentence (empty when all is well).
    problem: str = ""
    #: What to do about it.
    fix: str = ""
    #: The model Neon uses instead, when the configured one is missing but this one is there.
    fallback: str = ""

    @property
    def ok(self) -> bool:
        return not self.problem

    @property
    def message(self) -> str:
        return f"{self.problem} {self.fix}".strip()


class OllamaProvider(LLMProvider):
    """Chat with a local Ollama model.

    Tools are sent natively. If the model answers with a JSON tool call in plain
    text instead, the text is parsed leniently. If the model does not support
    tools at all, the tools are described in the system prompt and the model's
    JSON answers are parsed the same way.

    Thinking models such as qwen3 are asked not to think first (``think:
    false``), which makes them much quicker, and any ``<think>`` text that
    still comes back is removed, so it is never shown or read aloud.
    """

    name = "ollama"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        host: str = DEFAULT_OLLAMA_HOST,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        #: The model asked for in the settings (``model`` changes if Neon falls back to another).
        self.configured_model = model
        self.host = host.rstrip("/")
        self.timeout = timeout
        # None: not known yet; False: the model rejected native tools.
        self._native_tools: bool | None = None
        # Turned off if this Ollama rejects the "think" field.
        self._send_think = True
        #: The models Ollama has downloaded, as of the last :meth:`check_model`.
        self.installed: set[str] = set()
        self._client = httpx.Client(
            base_url=self.host,
            timeout=httpx.Timeout(timeout, connect=_CONNECT_TIMEOUT),
            transport=transport,
            # Never send local traffic through a system proxy.
            trust_env=not _is_loopback(self.host),
        )

    # -- public API ---------------------------------------------------------

    def chat(self, messages: list[Message], tools: list[ToolSchema] | None = None) -> LLMResponse:
        tools = list(tools or [])
        if tools and self._native_tools is not False:
            try:
                data = self._post_chat(self._native_payload(messages, tools))
            except _ToolsNotSupported:
                log.info("Model %s does not support native tools; using JSON prompting.", self.model)
                self._native_tools = False
            else:
                self._native_tools = True
                return self._parse_response(data, tools)
        try:
            data = self._post_chat(self._text_payload(messages, tools))
        except _ToolsNotSupported as exc:  # defensive: this request carries no tools
            raise LLMError(f"Ollama rejected the request: {exc}") from None
        return self._parse_response(data, tools)

    def health_check(self) -> list[str]:
        check = self.check_model()
        if check.ok:
            tip = self.model_size_tip()
            return [Notice(tip)] if tip else []
        return [Notice(check.message) if check.fallback else check.message]

    def model_size_tip(self) -> str | None:
        """A tip to use a bigger model when this computer has the memory for it (after :meth:`check_model`)."""
        return sizing.bigger_model_tip(self.model, self.installed, sizing.total_ram_gb())

    def check_model(self) -> ModelCheck:
        """Ask Ollama which models are downloaded (``/api/tags``) and check that ours is there.

        When it is missing but :data:`FALLBACK_MODEL` is there, Neon switches to
        that one for this session and says how to download the missing model.
        """
        try:
            response = self._client.get("/api/tags", timeout=_HEALTH_TIMEOUT)
        except httpx.HTTPError:
            return ModelCheck(self._unreachable_problem(), _UNREACHABLE_FIX)
        if response.status_code != 200:
            return ModelCheck(
                f"Ollama at {self.host} answered with HTTP {response.status_code}.",
                "Check OLLAMA_HOST in your .env file.",
            )
        try:
            models = response.json().get("models") or []
            names = {
                str(entry.get("name") or entry.get("model"))
                for entry in models
                if isinstance(entry, dict)
            }
        except (ValueError, AttributeError, TypeError):
            return ModelCheck(f"Ollama at {self.host} sent an unexpected reply.", "Check OLLAMA_HOST.")
        self.installed = names
        if _model_available(self.model, names):
            return ModelCheck()
        missing = self.model
        fallback = _installed_name(FALLBACK_MODEL, names) if missing != FALLBACK_MODEL else None
        if fallback is not None:
            log.info("Model %s is not downloaded; using %s instead", missing, fallback)
            self.model = fallback
            self._native_tools = None
            return ModelCheck(
                f"The model {missing} isn't downloaded yet, so Neon is using {fallback} for now.",
                f"For smarter answers, run: ollama pull {missing}",
                fallback=fallback,
            )
        return ModelCheck(
            f"The model {missing} isn't downloaded yet, so Neon can't answer questions.",
            f"To download it, run: ollama pull {missing}",
        )

    def close(self) -> None:
        self._client.close()

    # -- request building ---------------------------------------------------

    def _native_payload(self, messages: list[Message], tools: list[ToolSchema]) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [_clean_message(message) for message in messages],
            "tools": tools,
            "stream": False,
            **self._think_option(),
        }

    def _text_payload(self, messages: list[Message], tools: list[ToolSchema]) -> dict[str, Any]:
        """A request without the ``tools`` field: tool traffic is rendered as text."""
        converted: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role", "user")
            content = str(message.get("content") or "")
            if role == "assistant" and message.get("tool_calls"):
                parts = [content] if content.strip() else []
                for call in message["tool_calls"]:
                    function = call.get("function") if isinstance(call, dict) else None
                    if not isinstance(function, dict):
                        continue
                    parts.append(
                        json.dumps(
                            {
                                "name": function.get("name", ""),
                                "arguments": function.get("arguments") or {},
                            },
                            ensure_ascii=False,
                        )
                    )
                converted.append({"role": "assistant", "content": "\n".join(parts)})
            elif role == "tool":
                tool = message.get("tool_name") or "tool"
                converted.append({"role": "user", "content": f"[Result from {tool}]\n{content}"})
            else:
                converted.append({"role": role, "content": content})
        if tools:
            instructions = describe_tools_for_prompt(tools)
            if converted and converted[0]["role"] == "system":
                converted[0] = {
                    "role": "system",
                    "content": f"{converted[0]['content']}\n\n{instructions}",
                }
            else:
                converted.insert(0, {"role": "system", "content": instructions})
        return {"model": self.model, "messages": converted, "stream": False, **self._think_option()}

    def _think_option(self) -> dict[str, Any]:
        """Ask thinking models (qwen3 and others) to answer straight away, which is much quicker."""
        return {"think": False} if self._send_think else {}

    # -- HTTP ---------------------------------------------------------------

    def _post_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._post_chat_once(payload)
        except _ThinkNotSupported as exc:
            log.info("Ollama rejected the think option (%s); sending requests without it.", exc)
            self._send_think = False
            return self._post_chat_once({key: value for key, value in payload.items() if key != "think"})

    def _post_chat_once(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post("/api/chat", json=payload)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise LLMConnectionError(self._unreachable_message()) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"Ollama did not answer within {self.timeout:g} seconds. The model may "
                "still be loading: try again, or raise OLLAMA_TIMEOUT in your .env file."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMConnectionError(f"Could not talk to Ollama at {self.host}: {exc}") from exc

        if response.status_code != 200:
            detail = _error_detail(response)
            lowered = detail.lower()
            if response.status_code == 400 and "does not support tools" in lowered:
                raise _ToolsNotSupported(detail)
            if response.status_code == 400 and "think" in lowered and "think" in payload:
                raise _ThinkNotSupported(detail)
            if response.status_code == 404 and "model" in lowered and "not found" in lowered:
                raise LLMError(
                    f"The model {self.model} isn't downloaded yet. "
                    f"To download it, open PowerShell and run: ollama pull {self.model}"
                )
            raise LLMError(f"Ollama returned an error (HTTP {response.status_code}): {detail}")

        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError("Ollama sent a reply that is not valid JSON.") from exc
        if not isinstance(data, dict):
            raise LLMError("Ollama sent an unexpected reply.")
        if data.get("error"):
            raise LLMError(f"Ollama error: {data['error']}")
        return data

    def _parse_response(self, data: dict[str, Any], tools: list[ToolSchema]) -> LLMResponse:
        message = data.get("message")
        if not isinstance(message, dict):
            raise LLMError("Ollama sent an unexpected reply (no message).")
        content = strip_thinking(str(message.get("content") or "")).strip()

        calls: list[ToolCall] = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") if isinstance(raw, dict) else None
            if not isinstance(function, dict):
                continue
            call_id = raw.get("id")
            calls.append(
                ToolCall(
                    name=str(function.get("name") or "").strip(),
                    arguments=coerce_arguments(function.get("arguments")),
                    id=call_id if isinstance(call_id, str) else None,
                )
            )
        if calls:
            return LLMResponse(content=content, tool_calls=calls)
        if tools:
            return parse_text_response(content, tool_names(tools))
        return LLMResponse(content=content)

    def _unreachable_problem(self) -> str:
        return f"Can't reach Ollama at {self.host}."

    def _unreachable_message(self) -> str:
        return f"{self._unreachable_problem()} {_UNREACHABLE_FIX}"


_UNREACHABLE_FIX = (
    "Make sure Ollama is installed and running (open the Ollama app or run 'ollama serve'), "
    "or set NEON_PROVIDER=mock in .env to try Neon without a model."
)


def _clean_message(message: Message) -> dict[str, Any]:
    """Keep only the fields Ollama understands."""
    cleaned: dict[str, Any] = {
        "role": message.get("role", "user"),
        "content": str(message.get("content") or ""),
    }
    if message.get("tool_calls"):
        calls = []
        for call in message["tool_calls"]:
            function = call.get("function") if isinstance(call, dict) else None
            if not isinstance(function, dict):
                continue
            arguments = function.get("arguments")
            calls.append(
                {
                    "function": {
                        "name": str(function.get("name") or ""),
                        "arguments": arguments if isinstance(arguments, dict) else {},
                    }
                }
            )
        cleaned["tool_calls"] = calls
    if message.get("tool_name"):
        cleaned["tool_name"] = message["tool_name"]
    return cleaned


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("error"):
        return str(data["error"])
    text = response.text.strip()
    return text[:200] if text else (response.reason_phrase or "unknown error")


def _model_available(model: str, installed: set[str]) -> bool:
    if model in installed:
        return True
    return ":" not in model and f"{model}:latest" in installed


def _installed_name(model: str, installed: set[str]) -> str | None:
    """The name ``model`` is downloaded under ("llama3.2", or a size such as "llama3.2:1b"), if any."""
    if _model_available(model, installed):
        return model
    if ":" in model:
        return None
    sizes = sorted(name for name in installed if name.startswith(f"{model}:"))
    return sizes[0] if sizes else None


def _is_loopback(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
