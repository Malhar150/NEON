from __future__ import annotations

import json
from pathlib import Path

import pytest

from neon.memory import ConversationMemory


def turn(memory: ConversationMemory, index: int) -> None:
    """Add one full turn: user, assistant tool call, tool result, assistant reply."""
    memory.add({"role": "user", "content": f"question {index}"})
    memory.add(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "1"}}}],
        }
    )
    memory.add({"role": "tool", "content": "1 = 1", "tool_name": "calculator"})
    memory.add({"role": "assistant", "content": f"answer {index}"})


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "data" / "history.json"
    memory = ConversationMemory(path)
    assert len(memory) == 0
    turn(memory, 1)
    memory.save()

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert len(data["messages"]) == 4

    reloaded = ConversationMemory(path)
    assert reloaded.messages == memory.messages
    assert reloaded.messages[1]["tool_calls"][0]["function"]["name"] == "calculator"
    assert reloaded.messages[2]["tool_name"] == "calculator"


def test_in_memory_mode_writes_nothing(tmp_path: Path) -> None:
    memory = ConversationMemory()
    turn(memory, 1)
    memory.save()
    memory.clear()
    assert len(memory) == 0
    assert list(tmp_path.iterdir()) == []


def test_clear_persists_an_empty_history(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    memory = ConversationMemory(path)
    turn(memory, 1)
    memory.save()
    memory.clear()
    assert ConversationMemory(path).messages == []


def test_truncate_undoes_a_partial_turn() -> None:
    memory = ConversationMemory()
    turn(memory, 1)
    memory.add({"role": "user", "content": "unanswered"})
    memory.truncate(4)
    assert len(memory) == 4
    memory.truncate(-3)
    assert len(memory) == 0


def test_messages_returns_a_copy() -> None:
    memory = ConversationMemory()
    turn(memory, 1)
    copy = memory.messages
    copy[0]["content"] = "changed"
    copy[1]["tool_calls"][0]["function"]["name"] = "changed"
    assert memory.messages[0]["content"] == "question 1"
    assert memory.messages[1]["tool_calls"][0]["function"]["name"] == "calculator"


@pytest.mark.parametrize(
    "message",
    [
        {"role": "system", "content": "not stored"},
        {"role": "robot", "content": "?"},
        {"content": "no role"},
        {"role": "user", "content": 42},
        "just a string",
    ],
)
def test_invalid_messages_are_rejected(message: object) -> None:
    with pytest.raises(ValueError):
        ConversationMemory().add(message)  # type: ignore[arg-type]


def test_unknown_fields_are_dropped() -> None:
    memory = ConversationMemory()
    memory.add({"role": "user", "content": None, "secret": "x", "tool_calls": []})
    memory.add({"role": "assistant", "content": "hi", "tool_name": "only for tools"})
    assert memory.messages == [
        {"role": "user", "content": ""},
        {"role": "assistant", "content": "hi"},
    ]


def test_trimming_keeps_whole_turns(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    memory = ConversationMemory(path, max_messages=6)
    for index in range(3):
        turn(memory, index)
    memory.save()
    messages = ConversationMemory(path, max_messages=6).messages
    # 12 messages trimmed to at most 6, starting at a user message: the last turn only.
    assert messages[0] == {"role": "user", "content": "question 2"}
    assert len(messages) == 4


def test_max_messages_must_be_sensible() -> None:
    with pytest.raises(ValueError):
        ConversationMemory(max_messages=1)


def test_damaged_history_starts_fresh(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    path.write_text('{"messages": [', encoding="utf-8")
    memory = ConversationMemory(path)
    assert memory.messages == []
    assert len(list(tmp_path.glob("history.json.corrupt-*"))) == 1


def test_bad_entries_in_history_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    path.write_text(
        json.dumps(
            {
                "messages": [
                    {"role": "user", "content": "kept"},
                    {"role": "system", "content": "dropped"},
                    ["junk"],
                    {"role": "assistant", "content": "also kept"},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert [m["content"] for m in ConversationMemory(path).messages] == ["kept", "also kept"]


def test_unexpected_top_level_json_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    path.write_text('"just a string"', encoding="utf-8")
    assert ConversationMemory(path).messages == []
