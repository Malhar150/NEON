"""The saved reminders, timers and alarms (``<data dir>/reminders.json``).

There is one :class:`ReminderBook` per data folder in a running Neon
(:func:`book_for`), shared by the skills that add and cancel reminders and by
the scheduler that fires them, with a lock so they never trip over each other.
Every change is written to disk at once (atomically), so reminders survive a
restart.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from neon.storage import atomic_write_json, read_json

log = logging.getLogger(__name__)

REMINDERS_FILE = "reminders.json"
REMINDER = "reminder"
TIMER = "timer"
ALARM = "alarm"
KINDS = (REMINDER, TIMER, ALARM)


@dataclass(frozen=True)
class Reminder:
    """A reminder, a timer or an alarm."""

    id: int
    kind: str
    #: What to remind about, or a timer's or an alarm's label (may be empty for those).
    text: str
    #: When it goes off (timezone-aware).
    due: datetime
    created: datetime
    #: A timer's length in seconds (0 for reminders and alarms).
    seconds: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
            "due": self.due.isoformat(timespec="seconds"),
            "created": self.created.isoformat(timespec="seconds"),
            "seconds": self.seconds,
        }

    @classmethod
    def from_json(cls, data: Any) -> Reminder | None:
        """A reminder from the file, or None for an entry that is damaged."""
        if not isinstance(data, dict):
            return None
        try:
            identifier = data["id"]
            if isinstance(identifier, bool) or not isinstance(identifier, int):
                return None
            kind = data.get("kind", REMINDER)
            if kind not in KINDS:
                return None
            due = _moment(data["due"])
            created = _moment(data.get("created") or data["due"])
            seconds = data.get("seconds", 0)
            seconds = seconds if isinstance(seconds, int) and not isinstance(seconds, bool) else 0
            text = data.get("text", "")
            return cls(identifier, kind, text if isinstance(text, str) else "", due, created, max(0, seconds))
        except (KeyError, TypeError, ValueError):
            return None


def _moment(value: Any) -> datetime:
    if not isinstance(value, str):
        raise TypeError("not a date")
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo is not None else moment.astimezone()


class ReminderBook:
    """The reminders saved in one file. Safe to use from several threads."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._items: list[Reminder] | None = None

    def _load(self) -> list[Reminder]:
        if self._items is None:
            data = read_json(self.path, default={"reminders": []})
            raw = data.get("reminders") if isinstance(data, dict) else data
            items = [Reminder.from_json(entry) for entry in raw] if isinstance(raw, list) else []
            self._items = [item for item in items if item is not None]
        return self._items

    def _save(self, items: list[Reminder]) -> None:
        atomic_write_json(self.path, {"version": 1, "reminders": [item.to_json() for item in items]})
        self._items = items

    def all(self) -> list[Reminder]:
        """Every reminder, the soonest first."""
        with self._lock:
            return sorted(self._load(), key=lambda item: (item.due, item.id))

    def add(self, kind: str, text: str, due: datetime, created: datetime, seconds: int = 0) -> Reminder:
        """Save a new reminder. Raises ``OSError`` when the file can't be written (nothing is added)."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        with self._lock:
            items = list(self._load())
            reminder = Reminder(max((item.id for item in items), default=0) + 1, kind, text, due, created, seconds)
            self._save([*items, reminder])
            return reminder

    def remove(self, ids: set[int]) -> list[Reminder]:
        """Delete the reminders with these ids and return them. Raises ``OSError`` if it can't save."""
        with self._lock:
            items = self._load()
            removed = [item for item in items if item.id in ids]
            if removed:
                self._save([item for item in items if item.id not in ids])
            return removed

    def pop_due(self, moment: datetime) -> list[Reminder]:
        """Take out (and return) every reminder due at ``moment`` or before, the oldest first.

        If the file can't be written they are still returned, and forgotten in
        memory, so a reminder never goes off twice.
        """
        with self._lock:
            items = self._load()
            due = sorted((item for item in items if item.due <= moment), key=lambda item: (item.due, item.id))
            if not due:
                return []
            kept = [item for item in items if item.due > moment]
            try:
                self._save(kept)
            except OSError:
                log.warning("Could not save %s after reminders went off", self.path, exc_info=True)
                self._items = kept
            return due


_books: dict[Path, ReminderBook] = {}
_books_lock = threading.Lock()


def book_for(data_dir: str | Path) -> ReminderBook:
    """The reminder book of a data folder (the same object every time, so all parts of Neon share it)."""
    path = (Path(data_dir) / REMINDERS_FILE).resolve()
    with _books_lock:
        book = _books.get(path)
        if book is None:
            book = _books[path] = ReminderBook(path)
        return book
