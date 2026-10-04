from __future__ import annotations

from typing import Any

import pytest

from neon.llm import LLMError, LLMResponse, MockProvider, ToolCall
from neon.skills.registry import SkillRegistry


@pytest.fixture
def tools(registry: SkillRegistry) -> list[dict[str, Any]]:
    return registry.tool_schemas()


def user(text: str) -> list[dict[str, Any]]:
    return [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]


def test_script_is_replayed_in_order() -> None:
    call = ToolCall("calculator", {"expression": "1+1"})
    provider = MockProvider(["hello", call, [call, call], LLMResponse(content="bye")])
    assert provider.chat(user("a")).content == "hello"
    assert provider.chat(user("b")).tool_calls == [call]
    assert provider.chat(user("c")).tool_calls == [call, call]
    assert provider.chat(user("d")).content == "bye"
    with pytest.raises(LLMError, match="ran out of scripted responses"):
        provider.chat(user("e"))


def test_script_can_raise() -> None:
    provider = MockProvider([LLMError("model exploded")])
    with pytest.raises(LLMError, match="model exploded"):
        provider.chat(user("hi"))


def test_unsupported_script_item() -> None:
    with pytest.raises(TypeError):
        MockProvider([123]).chat(user("hi"))  # type: ignore[list-item]


def test_responder_sees_messages_and_tools(tools: list[dict[str, Any]]) -> None:
    seen: list[tuple[int, int]] = []

    def responder(messages: list[dict[str, Any]], offered: list[dict[str, Any]]) -> str:
        seen.append((len(messages), len(offered)))
        return "ok"

    provider = MockProvider(responder=responder)
    assert provider.chat(user("hi"), tools).content == "ok"
    assert seen == [(2, len(tools))]


def test_calls_are_recorded_as_copies() -> None:
    provider = MockProvider(["ok"])
    messages = user("hi")
    provider.chat(messages)
    messages[1]["content"] = "changed"
    recorded_messages, recorded_tools = provider.calls[0]
    assert recorded_messages[1]["content"] == "hi"
    assert recorded_tools == []


@pytest.mark.parametrize(
    ("text", "name", "arguments"),
    [
        ("what time is it?", "get_datetime", {}),
        ("What's the date today", "get_datetime", {}),
        ("which day is it", "get_datetime", {}),
        ("calculate (2 + 3) * 4", "calculator", {"expression": "(2 + 3) * 4"}),
        ("what is 12 * 7?", "calculator", {"expression": "12 * 7"}),
        ("how much is sqrt(16) + 1", "calculator", {"expression": "sqrt(16) + 1"}),
        ("2^10", "calculator", {"expression": "2^10"}),
        ("add note buy milk", "add_note", {"text": "buy milk"}),
        ("Add a note: call mom at 5", "add_note", {"text": "call mom at 5"}),
        ("add note tomorrow is a holiday", "add_note", {"text": "tomorrow is a holiday"}),
        ("add a note to buy eggs", "add_note", {"text": "buy eggs"}),
        ("remember tomatoes", "add_note", {"text": "tomatoes"}),
        ("please take a note that the wifi password changed", "add_note", {"text": "the wifi password changed"}),
        ("remember to water the plants", "add_note", {"text": "water the plants"}),
        ("list my notes", "list_notes", {}),
        ("show notes", "list_notes", {}),
        ("notes?", "list_notes", {}),
        ("search for python news", "web_search", {"query": "python news"}),
        ("look up the weather in Paris?", "web_search", {"query": "the weather in Paris"}),
        ("search the web for today's date", "web_search", {"query": "today's date"}),
    ],
)
def test_rule_based_routing(text: str, name: str, arguments: dict[str, Any], tools: list[dict[str, Any]]) -> None:
    response = MockProvider().chat(user(text), tools)
    assert response.tool_calls == [ToolCall(name, arguments)]


@pytest.mark.parametrize(
    "text",
    ["what is the meaning of life", "42", "tell me a joke", "notes about cats please"],
)
def test_rule_based_reply_without_skill(text: str, tools: list[dict[str, Any]]) -> None:
    response = MockProvider().chat(user(text), tools)
    assert response.tool_calls == []
    assert "mock provider" in response.content


def test_greeting(tools: list[dict[str, Any]]) -> None:
    response = MockProvider().chat(user("Hello Neon"), tools)
    assert response.content.startswith("Hello! I'm Neon.")
    assert "'add note buy milk'" in response.content


def test_empty_note_asks_for_text(tools: list[dict[str, Any]]) -> None:
    response = MockProvider().chat(user("add a note"), tools)
    assert response.tool_calls == []
    assert "What should the note say?" in response.content


def test_only_offered_skills_are_used() -> None:
    response = MockProvider().chat(user("what time is it?"), [])
    assert response.tool_calls == []
    assert "No skills are available" in response.content


def test_tool_results_become_the_reply() -> None:
    messages = user("x") + [
        {"role": "assistant", "content": "", "tool_calls": []},
        {"role": "tool", "content": "Saved note #1: a", "tool_name": "add_note"},
        {"role": "tool", "content": "Saved note #2: b", "tool_name": "add_note"},
    ]
    assert MockProvider().chat(messages).content == "Saved note #1: a\nSaved note #2: b"


def test_tool_error_becomes_an_apology() -> None:
    messages = user("x") + [{"role": "tool", "content": "Error: division by zero", "tool_name": "calculator"}]
    assert MockProvider().chat(messages).content == "Sorry, that didn't work: division by zero"
