"""ClaudeProvider tests against a fake Messages API (no network, no real key)."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest

from neon.config import load_settings
from neon.core.agent import Agent
from neon.llm import ClaudeProvider, LLMConnectionError, LLMError, create_provider
from neon.llm.claude import to_claude_messages, to_claude_tools
from neon.memory.history import ConversationMemory

CALCULATOR_TOOL = {
    "type": "function",
    "function": {
        "name": "calculator",
        "description": "Do arithmetic.",
        "parameters": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
    },
}


def make_provider(
    handler: Callable[[httpx.Request], httpx.Response], api_key: str | None = "sk-ant-test"
) -> ClaudeProvider:
    return ClaudeProvider(api_key, "claude-test", transport=httpx.MockTransport(handler))


def text_reply(text: str) -> dict[str, Any]:
    return {"type": "message", "role": "assistant", "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn"}


# -- conversion ---------------------------------------------------------------


def test_tools_are_converted_to_input_schema() -> None:
    [tool] = to_claude_tools([CALCULATOR_TOOL, {"type": "function"}])
    assert tool == {
        "name": "calculator",
        "description": "Do arithmetic.",
        "input_schema": CALCULATOR_TOOL["function"]["parameters"],
    }


def test_history_conversion_pairs_tool_use_and_results() -> None:
    system, messages = to_claude_messages(
        [
            {"role": "system", "content": "Be Neon."},
            {"role": "user", "content": "what is 6*7?"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "toolu_1", "function": {"name": "calculator", "arguments": {"expression": "6*7"}}}
                ],
            },
            {"role": "tool", "content": "6*7 = 42", "tool_name": "calculator", "tool_call_id": "toolu_1"},
            {"role": "assistant", "content": "It's 42."},
        ]
    )
    assert system == "Be Neon."
    assert messages == [
        {"role": "user", "content": [{"type": "text", "text": "what is 6*7?"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "toolu_1", "name": "calculator", "input": {"expression": "6*7"}}
            ],
        },
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "6*7 = 42"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "It's 42."}]},
    ]


def test_calls_without_ids_get_generated_ids_and_results_match_by_name() -> None:
    # History written while using Ollama has no tool-call ids.
    _, messages = to_claude_messages(
        [
            {"role": "user", "content": "time and a sum"},
            {
                "role": "assistant",
                "content": "Checking.",
                "tool_calls": [
                    {"function": {"name": "get_datetime", "arguments": {}}},
                    {"function": {"name": "calculator", "arguments": {"expression": "1+1"}}},
                ],
            },
            {"role": "tool", "content": "1+1 = 2", "tool_name": "calculator"},
            {"role": "tool", "content": "Error: clock broke", "tool_name": "get_datetime"},
        ]
    )
    uses = [b for b in messages[1]["content"] if b["type"] == "tool_use"]
    results = messages[2]["content"]
    assert [u["id"] for u in uses] == ["toolu_neon_1", "toolu_neon_2"]
    assert {r["tool_use_id"]: r["content"] for r in results} == {
        "toolu_neon_2": "1+1 = 2",
        "toolu_neon_1": "Error: clock broke",
    }
    assert [r.get("is_error", False) for r in results] == [False, True]


def test_missing_results_are_filled_and_orphans_become_text() -> None:
    _, messages = to_claude_messages(
        [
            {"role": "assistant", "content": "orphan assistant turn first"},
            {"role": "tool", "content": "stray", "tool_name": "x"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "a", "arguments": {}}}]},
            {"role": "user", "content": "never mind"},
        ]
    )
    assert messages[0]["role"] == "user"  # leading assistant turn dropped
    assert messages[0]["content"][0] == {"type": "text", "text": "[Result from x]\nstray"}
    # "stray" text and "hi" merge into one user message
    assert messages[0]["content"][1] == {"type": "text", "text": "hi"}
    filled = messages[2]["content"][0]
    assert filled["type"] == "tool_result" and filled["is_error"] is True
    assert messages[2]["content"][1] == {"type": "text", "text": "never mind"}
    roles = [m["role"] for m in messages]
    assert all(a != b for a, b in zip(roles, roles[1:]))


# -- HTTP ---------------------------------------------------------------------


def test_chat_sends_the_right_request_and_parses_tool_use() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "type": "message",
                "content": [
                    {"type": "text", "text": "Let me calculate."},
                    {"type": "tool_use", "id": "toolu_9", "name": "calculator", "input": {"expression": "6*7"}},
                ],
                "stop_reason": "tool_use",
            },
        )

    provider = make_provider(handler)
    response = provider.chat(
        [{"role": "system", "content": "Be Neon."}, {"role": "user", "content": "6*7?"}],
        [CALCULATOR_TOOL],
    )
    [request] = seen
    assert request.url.path == "/v1/messages"
    assert request.headers["x-api-key"] == "sk-ant-test"
    assert request.headers["anthropic-version"] == "2023-06-01"
    body = json.loads(request.content)
    assert body["model"] == "claude-test"
    assert body["system"] == "Be Neon."
    assert body["tools"][0]["name"] == "calculator"
    assert response.content == "Let me calculate."
    [call] = response.tool_calls
    assert (call.name, call.arguments, call.id) == ("calculator", {"expression": "6*7"}, "toolu_9")


def test_full_agent_turn_with_claude(registry) -> None:
    replies = iter(
        [
            {"type": "message", "stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "toolu_a", "name": "calculator", "input": {"expression": "6*7"}}]},
            text_reply("6 times 7 is 42."),
        ]
    )
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=next(replies))

    agent = Agent(make_provider(handler), registry, ConversationMemory())
    result = agent.chat("what is 6*7?")
    assert result.ok and result.reply == "6 times 7 is 42."
    second = bodies[1]["messages"]
    assert second[-1] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "toolu_a", "content": "6*7 = 42"}],
    }
    assert agent.memory.messages[2]["tool_call_id"] == "toolu_a"


def test_missing_key_gives_a_helpful_error_without_calling_the_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not run
        raise AssertionError("no request expected")

    provider = make_provider(handler, api_key=None)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        provider.chat([{"role": "user", "content": "hi"}])
    assert "ANTHROPIC_API_KEY" in provider.health_check()[0]


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"type": "error", "error": {"message": "invalid x-api-key"}}, "API key"),
        (400, {"type": "error", "error": {"message": "Your credit balance is too low"}}, "out of credit"),
        (429, {"type": "error", "error": {"message": "rate limited"}}, "rate limit"),
        (529, {"type": "error", "error": {"message": "Overloaded"}}, "overloaded"),
        (400, {"type": "error", "error": {"message": "messages: bad"}}, "messages: bad"),
    ],
)
def test_http_errors_become_readable_messages(status: int, body: dict, expected: str) -> None:
    provider = make_provider(lambda request: httpx.Response(status, json=body))
    with pytest.raises(LLMError, match=expected):
        provider.chat([{"role": "user", "content": "hi"}])


def test_connection_failure_is_a_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no internet", request=request)

    with pytest.raises(LLMConnectionError, match="internet"):
        make_provider(handler).chat([{"role": "user", "content": "hi"}])


def test_health_check_uses_the_free_models_endpoint() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    assert make_provider(handler).health_check() == []
    assert paths == ["/v1/models"]
    rejected = make_provider(lambda r: httpx.Response(401, json={}))
    assert "rejected" in rejected.health_check()[0]


def test_cut_off_reply_explains_itself() -> None:
    provider = make_provider(
        lambda r: httpx.Response(200, json={"type": "message", "content": [], "stop_reason": "max_tokens"})
    )
    assert "CLAUDE_MAX_TOKENS" in provider.chat([{"role": "user", "content": "hi"}]).content


# -- configuration ------------------------------------------------------------


def test_claude_settings_and_factory() -> None:
    settings = load_settings(
        None,
        environ={"NEON_PROVIDER": "claude", "ANTHROPIC_API_KEY": "sk-ant-secret", "CLAUDE_MAX_TOKENS": "300"},
    )
    assert settings.provider == "claude"
    assert settings.claude_model == "claude-haiku-5-5"
    assert settings.active_model == "claude-haiku-5-5"
    assert settings.claude_max_tokens == 300
    assert "sk-ant-secret" not in repr(settings)
    provider = create_provider(settings)
    try:
        assert isinstance(provider, ClaudeProvider)
        assert provider.describe() == "claude (claude-haiku-5-5)"
    finally:
        provider.close()
