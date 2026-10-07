from __future__ import annotations

import pytest

from neon.llm.base import ToolCall
from neon.llm.parsing import (
    coerce_arguments,
    describe_tools_for_prompt,
    parse_text_response,
    parse_text_tool_calls,
    strip_thinking,
    tool_names,
)

KNOWN = {"calculator", "get_datetime", "list_notes", "web_search"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            '{"name": "calculator", "arguments": {"expression": "2+2"}}',
            ToolCall("calculator", {"expression": "2+2"}),
        ),
        (
            '{"type": "function", "name": "get_datetime", "parameters": {}}',
            ToolCall("get_datetime", {}),
        ),
        (
            '```json\n{"tool": "web_search", "args": {"query": "news"}}\n```',
            ToolCall("web_search", {"query": "news"}),
        ),
        (
            '<tool_call>\n{"name": "list_notes", "arguments": {}}\n</tool_call>',
            ToolCall("list_notes", {}),
        ),
        (
            '{"function": {"name": "calculator", "arguments": "{\\"expression\\": \\"1+1\\"}"}}',
            ToolCall("calculator", {"expression": "1+1"}),
        ),
        (
            "{'name': 'calculator', 'arguments': {'expression': '3*3'}}",
            ToolCall("calculator", {"expression": "3*3"}),
        ),
        ('{"name": "list_notes"}', ToolCall("list_notes", {})),
        (
            'Sure, let me check. {"name": "get_datetime", "arguments": {}} One moment.',
            ToolCall("get_datetime", {}),
        ),
    ],
)
def test_text_tool_calls_are_parsed(text: str, expected: ToolCall) -> None:
    assert parse_text_tool_calls(text, KNOWN) == [expected]


def test_tool_calls_list_and_wrapper() -> None:
    text = (
        '{"tool_calls": [{"function": {"name": "list_notes", "arguments": {}}},'
        ' {"function": {"name": "get_datetime", "arguments": {}}}]}'
    )
    names = [call.name for call in parse_text_tool_calls(text, KNOWN)]
    assert names == ["list_notes", "get_datetime"]


def test_unknown_name_is_accepted_when_whole_answer_is_a_call() -> None:
    # The agent reports unknown skills back to the model, so keep the call.
    calls = parse_text_tool_calls('{"name": "teleport", "arguments": {"to": "Mars"}}', KNOWN)
    assert calls == [ToolCall("teleport", {"to": "Mars"})]


@pytest.mark.parametrize(
    "text",
    [
        "The answer is 4.",
        '{"name": "Bob", "age": 3}',
        '{"result": 4}',
        'Here is an example: {"name": "teleport", "arguments": {}}',
        '{"name": "teleport"}',
        "[1, 2, 3]",
        "{not json at all",
        "",
    ],
)
def test_ordinary_text_is_not_a_tool_call(text: str) -> None:
    assert parse_text_tool_calls(text, KNOWN) == []


def test_parse_text_response_returns_reply_text() -> None:
    response = parse_text_response("  Hello there!  ", KNOWN)
    assert response.content == "Hello there!"
    assert response.tool_calls == []


def test_parse_text_response_unwraps_json_reply() -> None:
    assert parse_text_response('{"reply": "Hi!"}', KNOWN).content == "Hi!"


def test_parse_text_response_tool_call() -> None:
    response = parse_text_response('{"name": "calculator", "arguments": {"expression": "1"}}', KNOWN)
    assert response.content == ""
    assert response.tool_calls == [ToolCall("calculator", {"expression": "1"})]


def test_thinking_is_removed() -> None:
    assert strip_thinking("<think>pondering...</think>Hello") == "Hello"
    assert strip_thinking("Hi <think>unfinished") == "Hi "
    assert strip_thinking("<think>\n\n</think>\n\nHello").strip() == "Hello"  # qwen3 with thinking off
    assert strip_thinking("I should greet them.</think>Hello") == "Hello"  # the opening tag was lost
    assert strip_thinking("<Think>a</Think>b<think>c</think>d") == "bd"
    assert strip_thinking("No thinking here.") == "No thinking here."
    response = parse_text_response(
        '<think>I should call a tool</think>{"name": "get_datetime", "arguments": {}}', KNOWN
    )
    assert response.tool_calls == [ToolCall("get_datetime", {})]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, {}),
        ("", {}),
        ("  ", {}),
        ({"a": 1}, {"a": 1}),
        ('{"a": 1}', {"a": 1}),
        ("not json", "not json"),
        ("[1, 2]", "[1, 2]"),
        (42, 42),
    ],
)
def test_coerce_arguments(raw: object, expected: object) -> None:
    assert coerce_arguments(raw) == expected


def test_tool_names_and_prompt_description() -> None:
    tools = [
        {
            "type": "function",
            "function": {
                "name": "calculator",
                "description": "Do math.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {"type": "function"},
        "garbage",
    ]
    assert tool_names(tools) == {"calculator"}
    prompt = describe_tools_for_prompt(tools[:1])
    assert "- calculator: Do math." in prompt
    assert '{"name": "<tool name>", "arguments": {<arguments>}}' in prompt
