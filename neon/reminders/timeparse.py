"""Understanding times and durations the way people say them, and saying them back.

* :func:`parse_duration`: "20 minutes", "twenty minutes", "an hour and a half",
  "1 hour 30 minutes", "90 seconds", "5 min".
* :func:`parse_clock`: "6pm", "at 6:30 pm", "18:30", "noon", "tomorrow at 9am",
  "7 in the morning", "at 8 tonight", "friday at 10".
* :func:`parse_when`: either of those, or "in 20 minutes".

Everything is relative to ``now`` (a timezone-aware local time), which the
callers pass in, so tests use a fixed clock. Problems raise :class:`TimeError`
with a plain sentence for the user.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

#: The furthest ahead a reminder can be set.
MAX_AHEAD = timedelta(days=365)


class TimeError(ValueError):
    """A time Neon could not use. ``str(error)`` is a plain sentence for the user.

    ``understood`` is True when the words were clearly a time, just not one
    Neon can use ("today at 6am" when it is already past 6).
    """

    def __init__(self, message: str, *, understood: bool = False) -> None:
        super().__init__(message)
        self.understood = understood


_UNITS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
}  # fmt: skip
_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}  # fmt: skip
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

_UNIT_RE = "|".join(sorted(_UNITS, key=len, reverse=True))
_NUMBER_WORD_RE = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:\s+(?P<ones>{'|'.join(k for k in _ONES if 0 < _ONES[k] < 10)}))?"
    rf"|(?P<single>{'|'.join(_ONES)}))\b"
)
_PART_RE = re.compile(rf"(?P<n>\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_RE})\b")
_JOIN_RE = re.compile(r"^(?:\s*,?\s*(?:and\s+)?)$")


def now() -> datetime:
    """The current local time, timezone-aware."""
    return datetime.now().astimezone()


def _numbers_to_digits(text: str) -> str:
    """ "twenty five minutes" -> "25 minutes" (number words become digits)."""

    def replace(match: re.Match[str]) -> str:
        if match.group("single"):
            return str(_ONES[match.group("single")])
        return str(_TENS[match.group("tens")] + (_ONES[match.group("ones")] if match.group("ones") else 0))

    return _NUMBER_WORD_RE.sub(replace, text)


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("-", " ")
    text = re.sub(r"[?!]+", " ", text)
    text = re.sub(r"\.(?!\d)", " ", text)  # full stops, but not "1.5"
    return " ".join(text.split())


def parse_duration(text: str) -> timedelta | None:
    """A length of time ("20 minutes", "an hour and a half"), or None if ``text`` is not one."""
    s = _normalize(text)
    s = re.sub(r"^(?:for|about|around|roughly|just)\s+", "", s)
    s = re.sub(r"\ba\s+couple\s+(?:of\s+)?", "2 ", s)
    s = re.sub(r"\b(?:half\s+an?\s+hour|half\s+hour)\b", "30 minutes", s)
    s = re.sub(r"\bhalf\s+a\s+minute\b", "30 seconds", s)
    s = re.sub(r"\b(?:a\s+)?quarter\s+(?:of\s+)?an?\s+hour\b", "15 minutes", s)
    s = re.sub(r"\b(?:a\s+)?quarter\s+hour\b", "15 minutes", s)
    s = _numbers_to_digits(s)
    s = re.sub(r"\b(?:an?|one)\s+(?=(?:" + _UNIT_RE + r")\b)", "1 ", s)
    # "1 and a half hours", "an hour and a half"
    s = re.sub(r"\b(\d+)\s+and\s+a\s+half\s+(" + _UNIT_RE + r")\b", lambda m: f"{m.group(1)}.5 {m.group(2)}", s)
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(" + _UNIT_RE + r")\s+and\s+a\s+half\b",
        lambda m: f"{float(m.group(1)) + 0.5:g} {m.group(2)}",
        s,
    )
    s = re.sub(r"(\d)(?=[a-z])", r"\1 ", s)
    if not s:
        return None
    seconds = 0.0
    position = 0
    for match in _PART_RE.finditer(s):
        if not _JOIN_RE.match(s[position : match.start()]):
            return None
        seconds += float(match.group("n")) * _UNITS[match.group("unit")]
        position = match.end()
    if position == 0 or s[position:].strip():
        return None
    if seconds <= 0:
        return None
    return timedelta(seconds=round(seconds))


def parse_clock(text: str, current: datetime) -> datetime | None:
    """A time of day, perhaps with a day ("6pm", "tomorrow at 7:30 am"), as the next such moment.

    Returns None when ``text`` is not a time of day. Raises :class:`TimeError`
    for a time that is clearly meant but impossible ("25:00", "today at 6am"
    when it is already past 6).
    """
    s = _normalize(text)
    s = re.sub(r"\b([ap])\s*m\b", r"\1m", s)  # "p m", "p.m." -> "pm"
    s = re.sub(r"\bo\s*'?\s*clock\b", "", s)
    s = _numbers_to_digits(s)
    s = re.sub(r"\b(\d{1,2})\s+(\d{2})\b", r"\1:\2", s)  # "six thirty" -> "6:30"
    s = re.sub(r"\bhalf\s+past\s+(\d{1,2})\b", r"\1:30", s)
    s = re.sub(r"\bquarter\s+past\s+(\d{1,2})\b", r"\1:15", s)

    day: int | None = None
    half: str | None = None  # "am" or "pm" from words such as "tonight" or "in the morning"

    def take(pattern: str) -> bool:
        nonlocal s
        found = re.search(pattern, s)
        if found is None:
            return False
        s = " ".join((s[: found.start()] + " " + s[found.end() :]).split())
        return True

    if take(r"\b(?:tomorrow|tmrw|tmr)\b"):
        day = 1
    elif take(r"\btoday\b"):
        day = 0
    if take(r"\btonight\b"):
        day = 0 if day is None else day
        half = "pm"
    if take(r"\b(?:this|in\s+the|tomorrow)\s+morning\b|\bmorning\b"):
        half = "am"
    elif take(r"\b(?:this|in\s+the)\s+(?:afternoon|evening)\b|\b(?:afternoon|evening)\b|\bat\s+night\b"):
        half = "pm"
    weekday: int | None = None
    for index, name in enumerate(_WEEKDAYS):
        if take(rf"\b(?:on\s+|next\s+|this\s+)?{name}\b"):
            weekday = index
            break

    s = re.sub(r"^(?:at|by|for|around|about|on)\s+", "", s).strip()
    s = re.sub(r"\s+(?:at|on)$", "", s).strip()
    ampm: str | None
    if s in ("noon", "midday", "12 noon"):
        hour, minute, ampm = 12, 0, "pm"
    elif s in ("midnight", "12 midnight"):
        hour, minute, ampm = 0, 0, "am"
    else:
        found = re.fullmatch(r"(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?P<ap>am|pm)?", s)
        if found is None:
            return None
        hour, minute = int(found.group("h")), int(found.group("m") or 0)
        said = found.group("ap")
        if minute > 59 or hour > 23 or (said and not 1 <= hour <= 12):
            raise TimeError(f'"{text.strip()}" is not a time of day. Try, for example: 6pm or 18:30.', understood=True)
        ampm = said or (half if 1 <= hour <= 12 else None)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        elif ampm is None and (hour > 12 or hour == 0 or found.group("h").startswith("0")):
            ampm = "24h"

    base = current.replace(second=0, microsecond=0)
    if weekday is not None:
        day = (weekday - current.weekday()) % 7
    candidates = [hour] if ampm else sorted({hour % 12, hour % 12 + 12})
    for days_ahead in ([day] if day is not None else [0, 1]):
        for candidate in candidates:
            moment = base.replace(hour=candidate, minute=minute) + timedelta(days=days_ahead)
            if moment > current:
                return moment
    if weekday is not None:
        return base.replace(hour=candidates[0], minute=minute) + timedelta(days=7)
    if day == 0:
        passed = base.replace(hour=candidates[-1], minute=minute)
        raise TimeError(f"It's already past {clock_text(passed)} today. Please pick a later time.", understood=True)
    return base.replace(hour=candidates[0], minute=minute) + timedelta(days=day or 0)


def parse_when(text: str, current: datetime) -> datetime:
    """When something should happen: "in 20 minutes", "at 6pm", "tomorrow at 9am", "5 minutes".

    Raises :class:`TimeError` with a plain sentence when the time can't be understood.
    """
    s = _normalize(text)
    if not s:
        raise TimeError("Please tell me when, for example: in 20 minutes, or at 6pm.")
    relative = re.match(r"^(?:in|after|within)\s+(?P<rest>.+)$", s)
    moment: datetime | None = None
    if relative:
        duration = parse_duration(relative.group("rest"))
        if duration is not None:
            moment = current + duration
    if moment is None:
        moment = parse_clock(s, current)
    if moment is None:
        duration = parse_duration(s)
        if duration is not None:
            moment = current + duration
    if moment is None:
        if re.search(r"\b(?:tomorrow|today|tonight|morning|evening|afternoon)\b", s) and not re.search(r"\d", s):
            raise TimeError("Please tell me the time too, for example: tomorrow at 9am.")
        raise TimeError(
            f'I couldn\'t understand the time "{text.strip()}". Try, for example: in 20 minutes, or at 6pm.'
        )
    if moment - current > MAX_AHEAD:
        raise TimeError("That's too far ahead. I can remember things for up to a year.", understood=True)
    return moment


# -- saying times back ----------------------------------------------------------------------


def clock_text(moment: datetime) -> str:
    """ "6:05 PM" (works the same on Windows, where strftime has no "%-I")."""
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def describe_time(moment: datetime, current: datetime) -> str:
    """ "6:05 PM", "7:00 AM tomorrow", "6:00 PM yesterday" or "9:00 AM on Friday 9 October"."""
    days = (moment.date() - current.date()).days
    text = clock_text(moment)
    if days == 0:
        return text
    if days == 1:
        return f"{text} tomorrow"
    if days == -1:
        return f"{text} yesterday"
    return f"{text} on {moment:%A} {moment.day} {moment:%B}"


def describe_duration(delta: timedelta) -> str:
    """ "20 minutes", "1 hour and 30 minutes", "45 seconds", "2 days and 3 hours"."""
    total = max(0, round(delta.total_seconds()))
    if total < 60:
        return _plural(total, "second")
    minutes = round(total / 60)
    days, rest = divmod(minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    parts = [_plural(value, unit) for value, unit in ((days, "day"), (hours, "hour"), (minutes, "minute")) if value]
    if days:
        parts = parts[:2]  # "2 days and 3 hours" is close enough
    return " and ".join(parts) if len(parts) <= 2 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def describe_until(moment: datetime, current: datetime) -> str:
    """ "in 20 minutes" (or "now")."""
    delta = moment - current
    if delta.total_seconds() < 1:
        return "now"
    return f"in {describe_duration(delta)}"


def _plural(value: int, unit: str) -> str:
    return f"{value} {unit}" if value == 1 else f"{value} {unit}s"
