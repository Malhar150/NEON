"""Skill: the current local date and time."""

from __future__ import annotations

from datetime import datetime

from neon.skills.registry import skill


def now() -> datetime:
    """The current local time, timezone-aware. Tests replace this function."""
    return datetime.now().astimezone()


def describe(moment: datetime) -> str:
    offset = moment.strftime("%z") or "+0000"
    utc_offset = f"UTC{offset[:3]}:{offset[3:5]}"
    zone = moment.tzname()
    zone_label = utc_offset if not zone or zone in ("UTC", utc_offset) else f"{zone}, {utc_offset}"
    return (
        f"It is {moment:%A}, {moment.day} {moment:%B} {moment.year}, "
        f"{moment:%H:%M} local time ({zone_label}). "
        f"ISO 8601: {moment.isoformat(timespec='seconds')}"
    )


@skill(
    name="get_datetime",
    description=(
        "Get the current local date and time, including the weekday and timezone. "
        "Use it for any question about the time, date, day, month or year."
    ),
)
def get_datetime() -> str:
    return describe(now())
