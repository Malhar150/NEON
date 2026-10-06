"""Skills: add and list notes, saved to ``<data dir>/notes.json``.

The file is rewritten atomically on every change, so it is never left
half-written, even if Neon is closed in the middle of saving.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from neon.skills.registry import SkillContext, SkillError, skill
from neon.storage import atomic_write_json, read_json

NOTES_FILE = "notes.json"
MAX_NOTE_LENGTH = 2000


def notes_path(context: SkillContext) -> Path:
    return Path(context.data_dir) / NOTES_FILE


def load_notes(path: Path) -> list[dict[str, Any]]:
    """Read the saved notes, skipping any malformed entries."""
    data = read_json(path, default={"notes": []})
    raw = data.get("notes") if isinstance(data, dict) else data
    notes: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return notes
    for entry in raw:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str):
            continue
        note_id = entry.get("id")
        if isinstance(note_id, bool) or not isinstance(note_id, int):
            note_id = max((n["id"] for n in notes), default=0) + 1
        created = entry.get("created_at")
        notes.append(
            {
                "id": note_id,
                "text": entry["text"],
                "created_at": created if isinstance(created, str) else "",
            }
        )
    return notes


def save_notes(path: Path, notes: list[dict[str, Any]]) -> None:
    atomic_write_json(path, {"version": 1, "notes": notes})


@skill(
    name="add_note",
    description="Save a note for the user, for example a reminder or a list item. Notes are kept on disk.",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "The text of the note."},
        },
        "required": ["text"],
    },
    action=True,
)
def add_note(text: str, context: SkillContext) -> str:
    text = text.strip()
    if not text:
        raise SkillError("the note is empty")
    if len(text) > MAX_NOTE_LENGTH:
        raise SkillError(f"the note is too long (max {MAX_NOTE_LENGTH} characters)")
    path = notes_path(context)
    notes = load_notes(path)
    note_id = max((note["id"] for note in notes), default=0) + 1
    notes.append(
        {
            "id": note_id,
            "text": text,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
    )
    try:
        save_notes(path, notes)
    except OSError as exc:
        raise SkillError(f"could not save the note to {path}: {exc}") from None
    return f"Saved note #{note_id}: {text}"


@skill(
    name="list_notes",
    description="List all of the user's saved notes, oldest first.",
)
def list_notes(context: SkillContext) -> str:
    notes = load_notes(notes_path(context))
    if not notes:
        return "You have no notes yet."
    header = "You have 1 note:" if len(notes) == 1 else f"You have {len(notes)} notes:"
    lines = [header]
    for note in notes:
        stamp = note["created_at"][:16].replace("T", " ")
        suffix = f" (added {stamp})" if stamp else ""
        lines.append(f"{note['id']}. {note['text']}{suffix}")
    return "\n".join(lines)
