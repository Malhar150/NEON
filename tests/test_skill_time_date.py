from __future__ import annotations

from datetime import datetime, timedelta, timezone

from neon.skills import SkillRegistry
from neon.skills.time_date import describe, get_datetime


def test_get_datetime_uses_the_clock(fixed_now: datetime) -> None:
    assert get_datetime() == (
        "It is Sunday, 4 October 2026, 18:30 local time (UTC+02:00). "
        "ISO 8601: 2026-10-04T18:30:15+02:00"
    )


def test_named_timezone_is_shown() -> None:
    moment = datetime(2026, 1, 9, 7, 5, tzinfo=timezone(timedelta(hours=-8), "PST"))
    assert describe(moment) == (
        "It is Friday, 9 January 2026, 07:05 local time (PST, UTC-08:00). "
        "ISO 8601: 2026-01-09T07:05:00-08:00"
    )


def test_utc_is_not_repeated() -> None:
    moment = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    assert "(UTC+00:00)" in describe(moment)


def test_runs_through_the_registry(registry: SkillRegistry, fixed_now: datetime) -> None:
    result = registry.execute("get_datetime", {})
    assert result.ok
    assert "4 October 2026" in result.output


def test_real_clock_works() -> None:
    assert str(datetime.now().year) in get_datetime()
