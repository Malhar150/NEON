"""The agent loop, driven by MockProvider."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from neon.config import Settings
from neon.core import DEFAULT_SYSTEM_PROMPT, Agent, build_agent
from neon.core.agent import EMPTY_REPLY
from neon.core.router import route
from neon.llm import LLMConnectionError, LLMResponse, MockProvider, ToolCall
from neon.memory import ConversationMemory
from neon.skills import SkillRegistry


@pytest.fixture
def memory(tmp_path: Path) -> ConversationMemory:
    return ConversationMemory(tmp_path / "data" / "history.json")


def make_agent(provider: MockProvider, registry: SkillRegistry, memory: ConversationMemory, **kwargs: Any) -> Agent:
    return Agent(provider, registry, memory, **kwargs)


def test_direct_reply(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider(["Hello! How can I help?"])
    result = make_agent(provider, registry, memory).chat("  hi  ")
    assert result.reply == "Hello! How can I help?"
    assert (result.ok, result.steps, result.skill_calls) == (True, 1, [])

    messages, tools = provider.calls[0]
    assert messages == [
        {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": "hi"},
    ]
    assert tools == registry.tool_schemas()


def test_skill_call_then_reply(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider([ToolCall("calculator", {"expression": "6*7"}), "6 times 7 is 42."])
    result = make_agent(provider, registry, memory).chat("what is 6*7?")

    assert result.reply == "6 times 7 is 42."
    assert result.steps == 2
    assert len(result.skill_calls) == 1
    record = result.skill_calls[0]
    assert (record.name, record.arguments, record.result.ok) == ("calculator", {"expression": "6*7"}, True)
    assert record.result.output == "6*7 = 42"

    second_request = provider.calls[1][0]
    assert second_request[-2] == {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "6*7"}}}],
    }
    assert second_request[-1] == {"role": "tool", "content": "6*7 = 42", "tool_name": "calculator"}
    assert [m["role"] for m in memory.messages] == ["user", "assistant", "tool", "assistant"]


def test_several_skill_calls_in_one_step(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider(
        [
            [ToolCall("add_note", {"text": "eggs"}), ToolCall("add_note", {"text": "milk"})],
            "Saved both.",
        ]
    )
    result = make_agent(provider, registry, memory).chat("note eggs and milk")
    assert [call.result.output for call in result.skill_calls] == [
        "Saved note #1: eggs",
        "Saved note #2: milk",
    ]
    assert "2. milk" in registry.execute("list_notes", {}).output


def test_unknown_skill_is_reported_back_to_the_model(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider([ToolCall("teleport", {"to": "Mars"}), "I can't teleport, sorry."])
    result = make_agent(provider, registry, memory).chat("beam me up")
    assert result.ok
    assert result.reply == "I can't teleport, sorry."
    tool_message = provider.calls[1][0][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["content"].startswith("Error: unknown skill 'teleport'. Available skills: add_note")


def test_bad_arguments_let_the_model_retry(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider(
        [
            ToolCall("calculator", {"expr": "1+1"}),
            ToolCall("calculator", "not even json"),
            ToolCall("calculator", {"expression": "1+1"}),
            "It's 2.",
        ]
    )
    result = make_agent(provider, registry, memory).chat("1+1?")
    outputs = [call.result.output for call in result.skill_calls]
    assert "missing required argument(s): expression" in outputs[0]
    assert "arguments must be a JSON object" in outputs[1]
    assert outputs[2] == "1+1 = 2"
    assert result.reply == "It's 2."
    # Unparseable arguments are stored as {} so the history stays valid for Ollama.
    assert memory.messages[3]["tool_calls"][0]["function"]["arguments"] == {}


def test_max_steps_guard(registry: SkillRegistry, memory: ConversationMemory, fixed_now: datetime) -> None:
    provider = MockProvider(responder=lambda messages, tools: ToolCall("get_datetime", {}))
    agent = make_agent(provider, registry, memory, max_steps=3)
    result = agent.chat("loop forever")
    assert not result.ok
    assert result.steps == 3
    assert len(provider.calls) == 3
    assert len(result.skill_calls) == 3
    assert "within 3 steps" in result.reply
    assert memory.messages[-1] == {"role": "assistant", "content": result.reply}


def test_model_errors_become_a_reply_and_the_turn_is_undone(
    registry: SkillRegistry, memory: ConversationMemory
) -> None:
    agent = make_agent(MockProvider(["first answer", LLMConnectionError("Can't reach Ollama.")]), registry, memory)
    agent.chat("first")
    result = agent.chat("second")
    assert result.reply == "Can't reach Ollama."
    assert not result.ok
    assert [m["content"] for m in memory.messages] == ["first", "first answer"]
    assert [m["content"] for m in ConversationMemory(memory.path).messages] == ["first", "first answer"]


def test_model_error_after_a_skill_call(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider([ToolCall("add_note", {"text": "x"}), LLMConnectionError("gone")])
    result = make_agent(provider, registry, memory).chat("note x")
    assert result.reply == "gone"
    assert len(result.skill_calls) == 1
    assert len(memory) == 0


def test_unexpected_errors_propagate_after_undoing_the_turn(
    registry: SkillRegistry, memory: ConversationMemory
) -> None:
    agent = make_agent(MockProvider([RuntimeError("bug")]), registry, memory)
    with pytest.raises(RuntimeError, match="bug"):
        agent.chat("hi")
    assert len(memory) == 0


def test_empty_message_is_not_sent(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider([])
    result = make_agent(provider, registry, memory).chat("   ")
    assert not result.ok
    assert provider.calls == []
    assert len(memory) == 0


def test_empty_model_reply_gets_a_fallback(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider([LLMResponse(content="   ")])
    assert make_agent(provider, registry, memory).chat("hi").reply == EMPTY_REPLY


def test_history_is_saved_and_used_after_restart(registry: SkillRegistry, memory: ConversationMemory) -> None:
    make_agent(MockProvider(["Nice to meet you, Ada."]), registry, memory).chat("I'm Ada")

    provider = MockProvider(["You are Ada."])
    restarted = make_agent(provider, registry, ConversationMemory(memory.path))
    restarted.chat("Who am I?")
    sent = provider.calls[0][0]
    assert [m["content"] for m in sent[1:]] == ["I'm Ada", "Nice to meet you, Ada.", "Who am I?"]


def test_reset_forgets_history_but_not_notes(registry: SkillRegistry, memory: ConversationMemory) -> None:
    agent = make_agent(MockProvider([ToolCall("add_note", {"text": "keep me"}), "Saved."]), registry, memory)
    agent.chat("add note keep me")
    agent.reset()
    assert len(memory) == 0
    assert ConversationMemory(memory.path).messages == []
    assert "keep me" in registry.execute("list_notes", {}).output


def test_history_window_keeps_the_current_turn(registry: SkillRegistry, memory: ConversationMemory) -> None:
    provider = MockProvider(responder=lambda messages, tools: "ok")
    agent = make_agent(provider, registry, memory, history_window=3)
    for index in range(5):
        agent.chat(f"message {index}")
    sent = provider.calls[-1][0]
    assert sent[0]["role"] == "system"
    assert sent[1]["role"] == "user"
    assert len(sent) <= 1 + 3
    assert sent[-1] == {"role": "user", "content": "message 4"}

    # A turn longer than the window is still sent in full.
    provider2 = MockProvider([ToolCall("get_datetime", {})] * 4 + ["done"])
    agent2 = make_agent(provider2, registry, ConversationMemory(), history_window=2, max_steps=6)
    agent2.chat("long turn")
    last = provider2.calls[-1][0]
    assert last[1] == {"role": "user", "content": "long turn"}
    assert len(last) == 1 + 1 + 4 * 2


@pytest.mark.parametrize(("kwargs"), [{"max_steps": 0}, {"history_window": 0}])
def test_invalid_limits(registry: SkillRegistry, kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        Agent(MockProvider(), registry, **kwargs)


def test_save_failures_do_not_break_the_chat(
    registry: SkillRegistry, memory: ConversationMemory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_save() -> None:
        raise PermissionError("read-only folder")

    monkeypatch.setattr(memory, "save", broken_save)
    result = make_agent(MockProvider(["still here"]), registry, memory).chat("hi")
    assert result.reply == "still here"
    assert "Could not save the conversation history" in caplog.text


def test_rule_based_mock_end_to_end(registry: SkillRegistry, memory: ConversationMemory, fixed_now: datetime) -> None:
    agent = make_agent(MockProvider(), registry, memory)
    assert "Sunday, 4 October 2026, 18:30" in agent.chat("what time is it?").reply
    assert agent.chat("calculate 2 + 3 * 4").reply == "2 + 3 * 4 = 14"
    assert agent.chat("add note buy milk").reply == "Saved note #1: buy milk"
    assert "1. buy milk" in agent.chat("list my notes").reply
    assert agent.chat("search for neon lights").reply == (
        "Sorry, that didn't work: I couldn't search the web just now: the search site didn't answer. "
        "Check that the computer is connected to the internet, then try again."
    )  # the tests have no internet (see conftest.py)
    assert agent.chat("calculate 1/0").reply == "Sorry, that didn't work: division by zero"


def test_build_agent_wires_everything(tmp_path: Path) -> None:
    settings = Settings(provider="mock", data_dir=tmp_path / "store", max_steps=4)
    agent = build_agent(settings)
    assert isinstance(agent.provider, MockProvider)
    assert agent.max_steps == 4
    assert agent.memory.path == tmp_path / "store" / "history.json"
    assert agent.skills.context.data_dir == tmp_path / "store"
    assert agent.skills.context.settings is settings
    assert {"add_note", "calculator", "get_datetime", "list_notes", "web_search", "open_app", "volume"} <= set(
        agent.skills.names()
    )
    assert agent.router is route

    agent.chat("add note wired")
    assert (tmp_path / "store" / "notes.json").exists()
    assert (tmp_path / "store" / "history.json").exists()

    custom = MockProvider(["hi"])
    assert build_agent(settings, provider=custom).provider is custom


def test_thinking_text_is_never_the_reply(registry: SkillRegistry, memory: ConversationMemory) -> None:
    agent = make_agent(
        MockProvider(
            [
                LLMResponse(content="<think>Use the calculator.</think>", tool_calls=[ToolCall("calculator", {"expression": "6*7"})]),
                "<think>It returned 42.</think>6 times 7 is 42.",
            ]
        ),
        registry,
        memory,
    )
    result = agent.chat("what is 6*7?")
    assert result.reply == "6 times 7 is 42."
    assert all("think" not in str(message.get("content")) for message in memory.messages)


def test_a_reply_that_is_only_thinking_gets_the_fallback(registry: SkillRegistry, memory: ConversationMemory) -> None:
    agent = make_agent(MockProvider(["<think>Hmm, what should I say?"]), registry, memory)
    assert agent.chat("hi").reply == EMPTY_REPLY
