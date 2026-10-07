"""The saved reminders and the scheduler that fires them, with a fake clock (no real waiting)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from neon.reminders import ALARM, REMINDER, TIMER, Reminder, ReminderBook, ReminderScheduler, book_for, due_message

IST = timezone(timedelta(hours=5, minutes=30))
START = datetime(2026, 10, 4, 18, 30, tzinfo=IST)


class FakeClock:
    """A clock that only moves when the test says so."""

    def __init__(self, moment: datetime = START) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def forward(self, **amount: float) -> None:
        self.moment += timedelta(**amount)


def heard() -> tuple[list[str], list[Reminder], object]:
    messages: list[str] = []
    reminders: list[Reminder] = []

    def on_due(message: str, reminder: Reminder) -> None:
        messages.append(message)
        reminders.append(reminder)

    return messages, reminders, on_due


# -- the book ------------------------------------------------------------------------------


def test_reminders_survive_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    book = ReminderBook(path)
    first = book.add(REMINDER, "drink water", START + timedelta(minutes=20), START)
    second = book.add(TIMER, "", START + timedelta(minutes=5), START, seconds=300)
    assert (first.id, second.id) == (1, 2)

    again = ReminderBook(path)  # a new Neon, reading the file
    assert [item.text for item in again.all()] == ["", "drink water"]  # the soonest first
    assert again.all()[0] == second
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == 1
    assert saved["reminders"][0] == {
        "id": 1,
        "kind": "reminder",
        "text": "drink water",
        "due": "2026-10-04T18:50:00+05:30",
        "created": "2026-10-04T18:30:00+05:30",
        "seconds": 0,
    }


def test_damaged_entries_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    good = {"id": 4, "kind": "alarm", "text": "", "due": "2026-10-05T07:00:00+05:30"}
    path.write_text(
        json.dumps(
            {"reminders": [good, {"id": "x"}, {"id": 5, "kind": "nap", "due": "2026"}, {"id": 6, "due": "soon"}, 7]}
        ),
        encoding="utf-8",
    )
    items = ReminderBook(path).all()
    assert [(item.id, item.kind) for item in items] == [(4, "alarm")]
    assert items[0].created == items[0].due


def test_a_corrupt_file_is_moved_aside(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text("{not json", encoding="utf-8")
    book = ReminderBook(path)
    assert book.all() == []
    assert list(tmp_path.glob("reminders.json.corrupt-*"))
    book.add(REMINDER, "fresh start", START, START)
    assert [item.text for item in ReminderBook(path).all()] == ["fresh start"]


def test_book_for_shares_one_book_per_folder(tmp_path: Path) -> None:
    assert book_for(tmp_path / "data") is book_for(tmp_path / "data")
    assert book_for(tmp_path / "data") is not book_for(tmp_path / "other")
    assert book_for(tmp_path / "data").path == (tmp_path / "data" / "reminders.json").resolve()


def test_remove(tmp_path: Path) -> None:
    book = ReminderBook(tmp_path / "reminders.json")
    kept = book.add(REMINDER, "a", START, START)
    gone = book.add(REMINDER, "b", START, START)
    assert book.remove({gone.id, 99}) == [gone]
    assert book.remove({99}) == []
    assert ReminderBook(book.path).all() == [kept]


# -- the scheduler ---------------------------------------------------------------------------


def test_reminders_go_off_when_due(tmp_path: Path) -> None:
    clock = FakeClock()
    book = ReminderBook(tmp_path / "reminders.json")
    book.add(REMINDER, "drink water", START + timedelta(minutes=20), START)
    book.add(TIMER, "pasta", START + timedelta(minutes=5), START, seconds=300)
    book.add(ALARM, "", START + timedelta(hours=12, minutes=30), START)
    messages, _, on_due = heard()
    scheduler = ReminderScheduler(book, on_due, clock=clock)  # type: ignore[arg-type]

    assert scheduler.check() == []
    clock.forward(minutes=5)
    assert scheduler.check() == ["Time's up! Your timer for 5 minutes (pasta) is done."]
    clock.forward(minutes=14, seconds=59)
    assert scheduler.check() == []
    clock.forward(seconds=1)
    assert scheduler.check() == ["Reminder: drink water."]
    assert scheduler.check() == []  # each one goes off once
    clock.forward(hours=12, minutes=10)
    assert scheduler.check() == ["Alarm: it's 7:00 AM."]
    assert messages == [
        "Time's up! Your timer for 5 minutes (pasta) is done.",
        "Reminder: drink water.",
        "Alarm: it's 7:00 AM.",
    ]
    assert ReminderBook(book.path).all() == []  # gone from the file too


def test_late_reminders_go_off_at_the_next_start_and_say_so(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    ReminderBook(path).add(REMINDER, "call mom", START, START - timedelta(hours=1))
    ReminderBook(path).add(REMINDER, "not yet", START + timedelta(days=1), START)
    clock = FakeClock(START + timedelta(hours=15))  # Neon was closed overnight
    messages, reminders, on_due = heard()
    ReminderScheduler(ReminderBook(path), on_due, clock=clock).check()  # type: ignore[arg-type]
    assert messages == ["Sorry, this one is late (it was due at 6:30 PM yesterday). Reminder: call mom."]
    assert [item.text for item in reminders] == ["call mom"]
    assert [item.text for item in ReminderBook(path).all()] == ["not yet"]


def test_a_few_seconds_late_is_not_late(tmp_path: Path) -> None:
    book = ReminderBook(tmp_path / "reminders.json")
    book.add(REMINDER, "stretch", START, START)
    messages, _, on_due = heard()
    ReminderScheduler(book, on_due, clock=FakeClock(START + timedelta(seconds=30))).check()  # type: ignore[arg-type]
    assert messages == ["Reminder: stretch."]


def test_one_broken_alert_does_not_stop_the_others(tmp_path: Path) -> None:
    book = ReminderBook(tmp_path / "reminders.json")
    book.add(REMINDER, "first", START, START)
    book.add(REMINDER, "second", START, START)
    seen: list[str] = []

    def on_due(message: str, reminder: Reminder) -> None:
        seen.append(message)
        raise RuntimeError("the window is gone")

    said = ReminderScheduler(book, on_due, clock=FakeClock()).check()
    assert said == seen == ["Reminder: first.", "Reminder: second."]


def test_the_scheduler_thread_checks_straight_away_and_stops(tmp_path: Path) -> None:
    book = ReminderBook(tmp_path / "reminders.json")
    book.add(REMINDER, "late one", START - timedelta(hours=2), START - timedelta(hours=3))
    fired = threading.Event()
    messages: list[str] = []

    def on_due(message: str, reminder: Reminder) -> None:
        messages.append(message)
        fired.set()

    scheduler = ReminderScheduler(book, on_due, clock=FakeClock(), interval=60)
    scheduler.start()
    scheduler.start()  # a second start does nothing
    assert fired.wait(10)
    scheduler.stop()
    assert scheduler.join(10)  # stops at once, without waiting for the 60-second interval
    assert messages == ["Sorry, this one is late (it was due at 4:30 PM). Reminder: late one."]


def test_a_broken_book_does_not_stop_the_scheduler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book = ReminderBook(tmp_path / "reminders.json")

    def broken(moment: datetime) -> list[Reminder]:
        raise OSError("disk gone")

    monkeypatch.setattr(book, "pop_due", broken)
    assert ReminderScheduler(book, lambda message, reminder: None, clock=FakeClock()).check() == []


def test_due_messages() -> None:
    def item(kind: str, text: str = "", seconds: int = 0) -> Reminder:
        return Reminder(1, kind, text, START, START, seconds)

    assert due_message(item(REMINDER, "drink water."), START) == "Reminder: drink water."
    assert due_message(item(REMINDER), START) == "Reminder!"
    assert due_message(item(TIMER, seconds=90), START) == "Time's up! Your timer for 2 minutes is done."
    assert due_message(item(TIMER), START) == "Time's up! Your timer is done."
    assert due_message(item(ALARM, "gym"), START) == "Alarm: it's 6:30 PM (gym)."
    assert due_message(item(ALARM), START + timedelta(days=2), late=True) == (
        "Sorry, this one is late (it was due at 6:30 PM on Sunday 4 October). Alarm: it's 6:30 PM."
    )
