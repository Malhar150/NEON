"""The reminder, timer and alarm skills, with a fixed clock (Sunday 4 October 2026, 18:30)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from neon.reminders import ReminderBook
from neon.skills import SkillRegistry
from neon.skills import reminders as module

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 10, 4, 18, 30, tzinfo=IST)
ONLY_WHILE_OPEN = "It only goes off while Neon is open."


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """The skills' clock; change ``clock[0]`` to move time on."""
    moment = [NOW]
    monkeypatch.setattr(module, "now", lambda: moment[0])
    return moment


def saved(data_dir: Path) -> list[tuple[str, str, datetime]]:
    """What a restarted Neon would read from the file."""
    return [(item.kind, item.text, item.due) for item in ReminderBook(data_dir / "reminders.json").all()]


def answers(registry: SkillRegistry, *replies: bool | None) -> list[str]:
    """Answer yes/no questions with ``replies`` (None: there is no way to ask)."""
    asked: list[str] = []
    queue = list(replies)

    def ask(question: str) -> bool:
        asked.append(question)
        reply = queue.pop(0)
        if reply is None:
            raise AssertionError("not asked")
        return reply

    registry.context.ask = None if replies == (None,) else ask
    return asked


def test_set_reminder(registry: SkillRegistry, data_dir: Path) -> None:
    result = registry.execute("set_reminder", {"text": "to drink water", "when": "in 20 minutes"})
    assert result.ok
    assert result.output == f"OK, I'll remind you at 6:50 PM (in 20 minutes): drink water. {ONLY_WHILE_OPEN}"
    assert saved(data_dir) == [("reminder", "drink water", NOW + timedelta(minutes=20))]
    assert registry.get("set_reminder").action  # type: ignore[union-attr]


def test_set_reminder_at_a_time(registry: SkillRegistry, data_dir: Path) -> None:
    result = registry.execute("set_reminder", {"text": "call mom", "when": "tomorrow at 6pm"})
    assert result.output == (
        f"OK, I'll remind you at 6:00 PM tomorrow (in 23 hours and 30 minutes): call mom. {ONLY_WHILE_OPEN}"
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"text": "", "when": "in 20 minutes"}, "What should I remind you about?"),
        ({"text": "stretch", "when": "later"}, 'I couldn\'t understand the time "later".'),
        ({"text": "stretch", "when": "today at 6am"}, "It's already past 6:00 AM today."),
        ({"text": "x" * 301, "when": "in 1 minute"}, "That's too long for a reminder"),
    ],
)
def test_set_reminder_problems(
    registry: SkillRegistry, data_dir: Path, arguments: dict[str, str], message: str
) -> None:
    result = registry.execute("set_reminder", arguments)
    assert not result.ok
    assert result.output.startswith(f"Error: {message}")
    assert saved(data_dir) == []  # nothing was set


def test_set_timer(registry: SkillRegistry, data_dir: Path) -> None:
    result = registry.execute("set_timer", {"duration": "five minutes"})
    assert result.output == f"Timer set for 5 minutes. It goes off at 6:35 PM. {ONLY_WHILE_OPEN}"
    result = registry.execute("set_timer", {"duration": "for 1 hour and a half", "label": "the pasta"})
    assert result.output == (
        f"Timer set for 1 hour and 30 minutes (the pasta). It goes off at 8:00 PM. {ONLY_WHILE_OPEN}"
    )
    items = ReminderBook(data_dir / "reminders.json").all()
    kinds = [(item.kind, item.seconds, item.text) for item in items]
    assert kinds == [("timer", 300, ""), ("timer", 5400, "the pasta")]


def test_set_timer_problems(registry: SkillRegistry) -> None:
    assert registry.execute("set_timer", {"duration": "a while"}).output == (
        "Error: I couldn't understand \"a while\" as a length of time. Try, for example: 5 minutes."
    )
    assert registry.execute("set_timer", {"duration": "3 days"}).output == (
        "Error: A timer can run for up to 24 hours. For longer, ask me for a reminder."
    )


def test_set_alarm(registry: SkillRegistry, data_dir: Path) -> None:
    result = registry.execute("set_alarm", {"time": "7am"})
    assert result.output == (
        f"Alarm set for 7:00 AM tomorrow, in 12 hours and 30 minutes. {ONLY_WHILE_OPEN} "
        "Leave Neon running (and the computer awake) for it to ring."
    )
    assert registry.execute("set_alarm", {"time": "in 10 minutes", "label": "tea"}).output.startswith(
        "Alarm set for 6:40 PM (tea), in 10 minutes."
    )
    assert [item[0] for item in saved(data_dir)] == ["alarm", "alarm"]
    assert registry.execute("set_alarm", {"time": "whenever"}).output.startswith("Error: I couldn't understand")


def test_list_reminders(registry: SkillRegistry, clock: list[datetime]) -> None:
    assert registry.execute("list_reminders", {}).output == "You have no reminders, timers or alarms."
    registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    registry.execute("set_timer", {"duration": "5 minutes", "label": "tea"})
    registry.execute("set_alarm", {"time": "7am"})
    clock[0] = NOW + timedelta(minutes=2)
    result = registry.execute("list_reminders", {})
    assert result.ok
    assert result.output == (
        "You have 3 reminders:\n"
        "1. Timer for 5 minutes (tea), done at 6:35 PM (in 3 minutes)\n"
        "2. Drink water, at 6:50 PM (in 18 minutes)\n"
        "3. Alarm at 7:00 AM tomorrow (in 12 hours and 28 minutes)\n"
        "They only go off while Neon is open."
    )
    assert not registry.get("list_reminders").action  # type: ignore[union-attr]


def test_cancel_one_by_its_words(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    registry.execute("set_reminder", {"text": "call mom", "when": "at 7pm"})
    asked = answers(registry)
    result = registry.execute("cancel_reminder", {"which": "the water", "kind": "any"})
    assert result.ok
    assert result.output == "Cancelled the reminder: drink water."
    assert asked == []  # only cancelling all of them asks first
    assert [item[1] for item in saved(data_dir)] == ["call mom"]


def test_cancel_by_kind_time_or_number(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("set_timer", {"duration": "5 minutes"})
    registry.execute("set_alarm", {"time": "7am"})
    registry.execute("set_reminder", {"text": "stretch", "when": "in 1 hour"})
    assert registry.execute("cancel_reminder", {"which": "timer", "kind": "timer"}).output == (
        "Cancelled the timer for 5 minutes."
    )
    assert registry.execute("cancel_reminder", {"which": "7am", "kind": "alarm"}).output == (
        "Cancelled the alarm at 7:00 AM tomorrow."
    )
    assert registry.execute("cancel_reminder", {"which": "number 1"}).output == "Cancelled the reminder: stretch."
    assert saved(data_dir) == []


def test_cancel_something_that_is_not_there(registry: SkillRegistry, data_dir: Path) -> None:
    assert registry.execute("cancel_reminder", {"which": "water"}).output == "Error: You have no reminders to cancel."
    registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    result = registry.execute("cancel_reminder", {"which": "gym"})
    assert not result.ok
    assert result.output == (
        'Error: I couldn\'t find one about "gym", so nothing was cancelled. You have: 1. Drink water, at 6:50 PM '
        "(in 20 minutes). Say which one, for example: cancel the water reminder."
    )
    assert len(saved(data_dir)) == 1


def test_cancel_when_several_match(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    registry.execute("set_reminder", {"text": "water the plants", "when": "in 1 hour"})
    result = registry.execute("cancel_reminder", {"which": "water"})
    assert not result.ok
    assert result.output.startswith("Error: More than one matches, so nothing was cancelled: Drink water")
    assert len(saved(data_dir)) == 2


def test_cancel_all_asks_first(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    registry.execute("set_timer", {"duration": "5 minutes"})

    asked = answers(registry, False)
    assert registry.execute("cancel_reminder", {"which": "all"}).output == "Error: OK, I didn't cancel your reminders."
    assert asked == ["Cancel all 2 reminders?"]
    assert len(saved(data_dir)) == 2

    answers(registry, None)  # no way to ask: nothing is cancelled
    result = registry.execute("cancel_reminder", {"which": "all"})
    assert result.output == (
        "Error: I need your OK before I cancel all your reminders, and I can't ask you here, so nothing was cancelled."
    )
    assert len(saved(data_dir)) == 2

    asked = answers(registry, True)
    result = registry.execute("cancel_reminder", {"which": "all"})
    assert result.ok
    assert result.output == "Cancelled all 2 reminders."
    assert saved(data_dir) == []


def test_cancel_all_of_one_kind(registry: SkillRegistry, data_dir: Path) -> None:
    registry.execute("set_timer", {"duration": "5 minutes"})
    registry.execute("set_reminder", {"text": "stretch", "when": "in 1 hour"})
    asked = answers(registry, True)
    assert registry.execute("cancel_reminder", {"which": "all", "kind": "timer"}).output == (
        "Cancelled the timer for 5 minutes."
    )
    assert asked == ["Cancel your only one (timer for 5 minutes)?"]
    assert [item[1] for item in saved(data_dir)] == ["stretch"]


def test_a_full_disk_sets_nothing(registry: SkillRegistry, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*args: object, **kwargs: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("neon.reminders.book.atomic_write_json", full)
    result = registry.execute("set_reminder", {"text": "drink water", "when": "in 20 minutes"})
    assert not result.ok
    assert result.output == "Error: I couldn't save it, so nothing was set (No space left on device)."
