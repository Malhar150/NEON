"""Times and durations the way people say them (a fixed clock: Sunday 4 October 2026, 18:30:15)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from neon.reminders.timeparse import (
    TimeError,
    clock_text,
    describe_duration,
    describe_time,
    describe_until,
    parse_clock,
    parse_duration,
    parse_when,
)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 10, 4, 18, 30, 15, tzinfo=IST)  # a Sunday evening


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("20 minutes", 1200),
        ("twenty minutes", 1200),
        ("twenty-five minutes", 1500),
        ("5 min", 300),
        ("5min", 300),
        ("5-minute", 300),
        ("an hour", 3600),
        ("1 hour 30 minutes", 5400),
        ("1 hour and 30 minutes", 5400),
        ("an hour and a half", 5400),
        ("one and a half hours", 5400),
        ("1.5 hours", 5400),
        ("half an hour", 1800),
        ("a quarter of an hour", 900),
        ("90 seconds", 90),
        ("thirty seconds", 30),
        ("2 hrs", 7200),
        ("a couple of minutes", 120),
        ("a minute", 60),
        ("for 10 minutes", 600),
        ("2 days 3 hours", 2 * 86400 + 3 * 3600),
    ],
)
def test_durations(text: str, seconds: int) -> None:
    assert parse_duration(text) == timedelta(seconds=seconds)


@pytest.mark.parametrize("text", ["", "soon", "6pm", "minutes", "0 minutes", "5 minutes then lunch", "five apples"])
def test_not_durations(text: str) -> None:
    assert parse_duration(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("in 20 minutes", NOW + timedelta(minutes=20)),
        ("in twenty minutes", NOW + timedelta(minutes=20)),
        ("in an hour", NOW + timedelta(hours=1)),
        ("after 90 seconds", NOW + timedelta(seconds=90)),
        ("20 minutes", NOW + timedelta(minutes=20)),
        ("at 7pm", at(4, 19)),
        ("at 6:45 pm", at(4, 18, 45)),
        ("at 6:45 p.m.", at(4, 18, 45)),
        ("6pm", at(5, 18)),  # already past today: tomorrow
        ("at 18:45", at(4, 18, 45)),
        ("at 7", at(4, 19)),  # no am/pm: the next 7 o'clock
        ("at seven", at(4, 19)),
        ("at 6", at(5, 6)),  # 6pm has passed, so 6am tomorrow
        ("six thirty pm", at(5, 18, 30)),
        ("at 7 o'clock", at(4, 19)),
        ("half past seven", at(4, 19, 30)),
        ("noon", at(5, 12)),
        ("midnight", at(5, 0)),
        ("tomorrow at 9am", at(5, 9)),
        ("at 9am tomorrow", at(5, 9)),
        ("tomorrow at 7", at(5, 7)),
        ("7 in the morning", at(5, 7)),
        ("tomorrow morning at 8", at(5, 8)),
        ("at 8 tonight", at(4, 20)),
        ("at 9 in the evening", at(4, 21)),
        ("friday at 10", at(9, 10)),
        ("on friday at 10pm", at(9, 22)),
        ("sunday at 5pm", at(11, 17)),  # today is Sunday, but 5pm has passed
        ("today at 11pm", at(4, 23)),
    ],
)
def test_when(text: str, expected: datetime) -> None:
    assert parse_when(text, NOW) == expected


@pytest.mark.parametrize(
    ("text", "message", "understood"),
    [
        ("", "Please tell me when, for example: in 20 minutes, or at 6pm.", False),
        ("blah", 'I couldn\'t understand the time "blah". Try, for example: in 20 minutes, or at 6pm.', False),
        ("tomorrow", "Please tell me the time too, for example: tomorrow at 9am.", False),
        ("today at 6am", "It's already past 6:00 AM today. Please pick a later time.", True),
        ("at 25:00", '"at 25:00" is not a time of day. Try, for example: 6pm or 18:30.', True),
        ("at 13pm", '"at 13pm" is not a time of day. Try, for example: 6pm or 18:30.', True),
        ("in 400 days", "That's too far ahead. I can remember things for up to a year.", True),
    ],
)
def test_times_that_cannot_be_used(text: str, message: str, understood: bool) -> None:
    with pytest.raises(TimeError) as info:
        parse_when(text, NOW)
    assert str(info.value) == message
    assert info.value.understood is understood


def test_parse_clock_ignores_durations() -> None:
    assert parse_clock("20 minutes", NOW) is None
    assert parse_clock("call mom", NOW) is None


def test_describing_times() -> None:
    assert clock_text(at(4, 0, 5)) == "12:05 AM"
    assert clock_text(at(4, 12)) == "12:00 PM"
    assert clock_text(at(4, 18, 5)) == "6:05 PM"
    assert describe_time(at(4, 19), NOW) == "7:00 PM"
    assert describe_time(at(5, 7), NOW) == "7:00 AM tomorrow"
    assert describe_time(at(3, 18), NOW) == "6:00 PM yesterday"
    assert describe_time(at(9, 10), NOW) == "10:00 AM on Friday 9 October"


def test_describing_durations() -> None:
    assert describe_duration(timedelta(seconds=1)) == "1 second"
    assert describe_duration(timedelta(seconds=45)) == "45 seconds"
    assert describe_duration(timedelta(seconds=90)) == "2 minutes"
    assert describe_duration(timedelta(minutes=1)) == "1 minute"
    assert describe_duration(timedelta(minutes=90)) == "1 hour and 30 minutes"
    assert describe_duration(timedelta(hours=23, minutes=29, seconds=45)) == "23 hours and 30 minutes"
    assert describe_duration(timedelta(days=2, hours=3, minutes=4)) == "2 days and 3 hours"
    assert describe_until(NOW + timedelta(minutes=20), NOW) == "in 20 minutes"
    assert describe_until(NOW, NOW) == "now"
