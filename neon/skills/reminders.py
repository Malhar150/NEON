"""Skills: reminders, timers and alarms (saved in ``<data dir>/reminders.json``).

They work fully offline. They go off only while Neon is open (see
``neon/reminders/scheduler.py``); every reply that sets one says so. Plain
commands such as "remind me in 20 minutes to drink water" or "set a timer for
5 minutes" reach these skills straight away, without the model (see
``neon/core/router.py``).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from neon.reminders.book import ALARM, KINDS, REMINDER, TIMER, Reminder, ReminderBook, book_for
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
from neon.skills.registry import SkillContext, SkillError, skill

ONLY_WHILE_OPEN = "It only goes off while Neon is open."
MAX_TEXT = 300
_WORD_RE = re.compile(r"[a-z0-9']+")
_SKIP_WORDS = frozenset(
    {"the", "a", "an", "my", "to", "about", "for", "that", "this", "me", "reminder", "reminders", "timer",
     "timers", "alarm", "alarms", "one", "please", "called", "named", "of", "at", "in", "on"}
)  # fmt: skip
_ALL_WORDS = frozenset({"all", "everything", "every", "them", "both"})


def now() -> datetime:
    """The current local time, timezone-aware. Tests replace this function."""
    return datetime.now().astimezone()


def _book(context: SkillContext) -> ReminderBook:
    return book_for(context.data_dir)


def _clean(text: str) -> str:
    text = " ".join(text.split()).strip(" .,!")
    text = re.sub(r"^(?:to|that|about)\s+", "", text, flags=re.IGNORECASE)
    if len(text) > MAX_TEXT:
        raise SkillError(f"That's too long for a reminder (at most {MAX_TEXT} characters).")
    return text


def _save(book: ReminderBook, kind: str, text: str, due: datetime, current: datetime, seconds: int = 0) -> Reminder:
    try:
        return book.add(kind, text, due, current, seconds)
    except OSError as exc:
        raise SkillError(f"I couldn't save it, so nothing was set ({exc}).") from None


@skill(
    name="set_reminder",
    description=(
        "Remind the user about something later, for example 'remind me in 20 minutes to drink water' "
        "or 'remind me at 6pm to call mom'. Pass 'when' exactly as the user said it."
    ),
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "What to remind them about, e.g. 'drink water'."},
            "when": {
                "type": "string",
                "description": "When, in the user's words: 'in 20 minutes', 'at 6pm', 'tomorrow at 9am'.",
            },
        },
        "required": ["text", "when"],
    },
    action=True,
)
def set_reminder(text: str, when: str, context: SkillContext) -> str:
    text = _clean(text)
    if not text:
        raise SkillError("What should I remind you about? For example: remind me in 20 minutes to drink water.")
    current = now()
    try:
        due = parse_when(when, current)
    except TimeError as exc:
        raise SkillError(str(exc)) from None
    _save(_book(context), REMINDER, text, due, current)
    return (
        f"OK, I'll remind you at {describe_time(due, current)} ({describe_until(due, current)}): {text}. "
        f"{ONLY_WHILE_OPEN}"
    )


@skill(
    name="set_timer",
    description="Start a countdown timer, for example for 5 minutes or 1 hour and 30 minutes.",
    parameters={
        "type": "object",
        "properties": {
            "duration": {"type": "string", "description": "How long, in the user's words: '5 minutes', 'an hour'."},
            "label": {"type": "string", "description": "What the timer is for, if the user said (e.g. 'pasta')."},
        },
        "required": ["duration"],
    },
    action=True,
)
def set_timer(duration: str, context: SkillContext, label: str = "") -> str:
    length = parse_duration(re.sub(r"^\s*(?:in|for)\s+", "", duration, flags=re.IGNORECASE))
    if length is None:
        raise SkillError(
            f'I couldn\'t understand "{duration.strip()}" as a length of time. Try, for example: 5 minutes.'
        )
    if length > timedelta(days=1):
        raise SkillError("A timer can run for up to 24 hours. For longer, ask me for a reminder.")
    current = now()
    due = current + length
    label = _clean(label)
    _save(_book(context), TIMER, label, due, current, round(length.total_seconds()))
    what = f"Timer set for {describe_duration(length)}" + (f" ({label})" if label else "")
    return f"{what}. It goes off at {describe_time(due, current)}. {ONLY_WHILE_OPEN}"


@skill(
    name="set_alarm",
    description="Set an alarm for a time of day, for example 7am or 6:30 tomorrow.",
    parameters={
        "type": "object",
        "properties": {
            "time": {"type": "string", "description": "The time, in the user's words: '7am', '6:30 tomorrow'."},
            "label": {"type": "string", "description": "What the alarm is for, if the user said."},
        },
        "required": ["time"],
    },
    action=True,
)
def set_alarm(time: str, context: SkillContext, label: str = "") -> str:
    current = now()
    try:
        due = parse_clock(time, current) or parse_when(time, current)
    except TimeError as exc:
        raise SkillError(str(exc)) from None
    label = _clean(label)
    _save(_book(context), ALARM, label, due, current)
    what = f"Alarm set for {describe_time(due, current)}" + (f" ({label})" if label else "")
    return (
        f"{what}, {describe_until(due, current)}. {ONLY_WHILE_OPEN} "
        "Leave Neon running (and the computer awake) for it to ring."
    )


@skill(
    name="list_reminders",
    description="List the user's reminders, timers and alarms that have not gone off yet.",
)
def list_reminders(context: SkillContext) -> str:
    items = _book(context).all()
    if not items:
        return "You have no reminders, timers or alarms."
    current = now()
    count = len(items)
    lines = ["You have 1 reminder:" if count == 1 else f"You have {count} reminders:"]
    for number, item in enumerate(items, start=1):
        lines.append(f"{number}. {describe(item, current)}")
    lines.append("They only go off while Neon is open.")
    return "\n".join(lines)


def describe(item: Reminder, current: datetime) -> str:
    """One reminder in a list: "Drink water, at 6:20 PM (in 15 minutes)"."""
    when = f"{describe_time(item.due, current)} ({describe_until(item.due, current)})"
    if item.kind == TIMER:
        length = describe_duration(timedelta(seconds=item.seconds)) if item.seconds else ""
        name = f"Timer for {length}" if length else "Timer"
        if item.text:
            name += f" ({item.text})"
        return f"{name}, done at {when}"
    if item.kind == ALARM:
        return f"Alarm at {when}" + (f" ({item.text})" if item.text else "")
    return f"{item.text[:1].upper()}{item.text[1:]}, at {when}"


@skill(
    name="cancel_reminder",
    description=(
        "Cancel a reminder, timer or alarm. 'which' says which one in the user's words (for example "
        "'water', 'call mom' or a number from the list), or 'all' to cancel all of them. Cancelling all "
        "asks the user to confirm first, so do not ask them yourself."
    ),
    parameters={
        "type": "object",
        "properties": {
            "which": {"type": "string", "description": "Words from the reminder, its number, or 'all'."},
            "kind": {"type": "string", "enum": [*KINDS, "any"], "description": "Only this kind (default any)."},
        },
        "required": ["which"],
    },
    action=True,
)
def cancel_reminder(which: str, context: SkillContext, kind: str = "any") -> str:
    book = _book(context)
    items = [item for item in book.all() if kind == "any" or item.kind == kind]
    noun = "reminders" if kind in ("any", REMINDER) else f"{kind}s"
    words = _WORD_RE.findall(which.lower())
    if not items:
        raise SkillError(f"You have no {noun} to cancel.")
    current = now()

    if set(words) & _ALL_WORDS:
        targets = items
        if len(items) > 1:
            question = f"Cancel all {len(items)} {noun}?"
        else:
            question = f"Cancel your only one ({name(items[0], current)})?"
        answer = context.confirm(question)
        if answer is None:
            raise SkillError(
                f"I need your OK before I cancel all your {noun}, and I can't ask you here, so nothing was cancelled."
            )
        if not answer:
            raise SkillError(f"OK, I didn't cancel your {noun}.")
    else:
        targets = _matching(items, words)
        if len(targets) != 1:
            if len(targets) > 1:
                listed = "; ".join(describe(item, current) for item in targets)
                problem = f"More than one matches, so nothing was cancelled: {listed}."
            else:
                listed = "; ".join(f"{n}. {describe(item, current)}" for n, item in enumerate(items, start=1))
                about = f' about "{which.strip()}"' if which.strip() else ""
                problem = f"I couldn't find one{about}, so nothing was cancelled. You have: {listed}."
            raise SkillError(f"{problem} Say which one, for example: cancel the {_example(items[0])} {items[0].kind}.")

    try:
        removed = book.remove({item.id for item in targets})
    except OSError as exc:
        raise SkillError(f"I couldn't save the change, so nothing was cancelled ({exc}).") from None
    if not removed:
        raise SkillError("It had already gone off, so there was nothing to cancel.")
    if len(removed) == 1:
        if removed[0].kind == REMINDER:
            return f"Cancelled the reminder: {name(removed[0], current)}."
        return f"Cancelled the {name(removed[0], current)}."
    return f"Cancelled all {len(removed)} {noun}."


def name(item: Reminder, current: datetime) -> str:
    """A reminder's short name: "drink water", "timer for 5 minutes", "alarm at 7:00 AM tomorrow"."""
    if item.kind == TIMER:
        length = describe_duration(timedelta(seconds=item.seconds)) if item.seconds else ""
        text = f"timer for {length}" if length else "timer"
    elif item.kind == ALARM:
        text = f"alarm at {describe_time(item.due, current)}"
    else:
        return item.text or "reminder"
    return f"{text} ({item.text})" if item.text else text


def _example(item: Reminder) -> str:
    words = [word for word in _WORD_RE.findall(item.text.lower()) if word not in _SKIP_WORDS]
    if words:
        return words[-1]
    if item.kind == ALARM:
        return _short_clock(item.due)
    return "first"


def _short_clock(moment: datetime) -> str:
    """ "7am", "6:30pm"."""
    hour = moment.hour % 12 or 12
    minutes = f":{moment.minute:02d}" if moment.minute else ""
    return f"{hour}{minutes}{'am' if moment.hour < 12 else 'pm'}"


def _matching(items: list[Reminder], words: list[str]) -> list[Reminder]:
    """The reminders that ``words`` point to: a number from the list, or words from the reminder."""
    position = [word for word in words if word not in ("number", "no")]
    if len(position) == 1 and position[0].isdigit() and 1 <= int(position[0]) <= len(items):
        return [items[int(position[0]) - 1]]  # "cancel number 2", as in the list
    wanted = {word for word in words if word not in _SKIP_WORDS}
    if not wanted:
        # "cancel the timer": the only timer (or alarm) there is.
        kinds = {word.rstrip("s") for word in words} & set(KINDS)
        return [item for item in items if item.kind in kinds] if kinds else []
    found = []
    for item in items:
        said = f"{item.text} {clock_text(item.due)} {_short_clock(item.due)} {item.due.hour % 12 or 12}"
        text = set(_WORD_RE.findall(said.lower()))
        text |= {word.rstrip("s") for word in text}
        if all(word in text or word.rstrip("s") in text for word in wanted):
            found.append(item)
    return found
