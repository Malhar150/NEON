from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from neon.skills import SkillContext, SkillRegistry, discover_skills
from neon.skills.notes import MAX_NOTE_LENGTH, load_notes


def notes_file(data_dir: Path) -> Path:
    return data_dir / "notes.json"


def test_list_with_no_notes(registry: SkillRegistry, data_dir: Path) -> None:
    result = registry.execute("list_notes", {})
    assert result.ok
    assert result.output == "You have no notes yet."
    assert not notes_file(data_dir).exists()


def test_add_and_list_notes(registry: SkillRegistry, data_dir: Path) -> None:
    first = registry.execute("add_note", {"text": "  buy milk  "})
    assert first.ok
    assert first.output == "Saved note #1: buy milk"
    assert registry.execute("add_note", {"text": "call mom"}).output == "Saved note #2: call mom"

    listing = registry.execute("list_notes", {}).output.splitlines()
    assert listing[0] == "You have 2 notes:"
    assert listing[1].startswith("1. buy milk (added ")
    assert listing[2].startswith("2. call mom (added ")

    data = json.loads(notes_file(data_dir).read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert [note["text"] for note in data["notes"]] == ["buy milk", "call mom"]
    assert [note["id"] for note in data["notes"]] == [1, 2]
    assert all(note["created_at"] for note in data["notes"])


def test_single_note_wording(registry: SkillRegistry) -> None:
    registry.execute("add_note", {"text": "only one"})
    assert registry.execute("list_notes", {}).output.startswith("You have 1 note:\n1. only one")


def test_notes_survive_a_restart(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("add_note", {"text": "persist me"})
    fresh = discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir)))
    assert "1. persist me" in fresh.execute("list_notes", {}).output
    assert fresh.execute("add_note", {"text": "next"}).output == "Saved note #2: next"


def test_unicode_notes_are_stored_readably(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("add_note", {"text": "café ☕ 東京"})
    raw = notes_file(data_dir).read_text(encoding="utf-8")
    assert "café ☕ 東京" in raw
    assert "café ☕ 東京" in registry.execute("list_notes", {}).output


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"text": "   "}, "Error: the note is empty"),
        ({"text": "x" * (MAX_NOTE_LENGTH + 1)}, "Error: the note is too long"),
        ({}, "missing required argument(s): text"),
    ],
)
def test_invalid_notes(registry: SkillRegistry, data_dir: Path, arguments: dict, message: str) -> None:
    result = registry.execute("add_note", arguments)
    assert not result.ok
    assert message in result.output
    assert not notes_file(data_dir).exists()


def test_writes_leave_no_temporary_files(registry: SkillRegistry, data_dir: Path) -> None:
    for index in range(5):
        registry.execute("add_note", {"text": f"note {index}"})
    assert sorted(path.name for path in data_dir.iterdir()) == ["notes.json"]


def test_failed_write_keeps_the_old_file(
    registry: SkillRegistry, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.execute("add_note", {"text": "safe"})
    before = notes_file(data_dir).read_text(encoding="utf-8")

    def broken_replace(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    result = registry.execute("add_note", {"text": "lost"})
    assert not result.ok
    assert "could not save the note" in result.output
    assert "disk full" in result.output
    monkeypatch.undo()
    assert notes_file(data_dir).read_text(encoding="utf-8") == before
    assert sorted(path.name for path in data_dir.iterdir()) == ["notes.json"]


def test_corrupt_notes_file_is_set_aside(registry: SkillRegistry, data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    notes_file(data_dir).write_text("{this is not json", encoding="utf-8")
    assert registry.execute("list_notes", {}).output == "You have no notes yet."
    backups = list(data_dir.glob("notes.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{this is not json"
    assert registry.execute("add_note", {"text": "fresh start"}).output == "Saved note #1: fresh start"


def test_malformed_entries_are_skipped(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    notes_file(data_dir).write_text(
        json.dumps(
            {
                "notes": [
                    {"id": 4, "text": "kept", "created_at": "2026-01-01T09:00:00+00:00"},
                    {"text": "no id"},
                    {"id": 9, "text": 123},
                    "junk",
                    {"id": True, "text": "bool id"},
                ]
            }
        ),
        encoding="utf-8",
    )
    notes = load_notes(notes_file(data_dir))
    assert [(note["id"], note["text"]) for note in notes] == [(4, "kept"), (5, "no id"), (6, "bool id")]


def test_plain_list_file_is_accepted(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    notes_file(data_dir).write_text('[{"id": 1, "text": "old format"}]', encoding="utf-8")
    assert load_notes(notes_file(data_dir))[0]["text"] == "old format"
