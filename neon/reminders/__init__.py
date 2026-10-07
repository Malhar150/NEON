"""Reminders, timers and alarms, fully offline.

* ``timeparse.py``: "in 20 minutes", "at 6pm", "tomorrow at 9am", and saying times back.
* ``book.py``: the saved reminders (``data/reminders.json``), shared by the skills and the scheduler.
* ``scheduler.py``: a background thread that makes them go off while Neon is open.
* ``sound.py``: a short sound for the window.

The skills that set, list and cancel them are in ``neon/skills/reminders.py``.
"""

from neon.reminders.book import ALARM, KINDS, REMINDER, TIMER, Reminder, ReminderBook, book_for
from neon.reminders.scheduler import ReminderScheduler, due_message
from neon.reminders.timeparse import TimeError, parse_clock, parse_duration, parse_when

__all__ = [
    "ALARM",
    "KINDS",
    "REMINDER",
    "TIMER",
    "Reminder",
    "ReminderBook",
    "ReminderScheduler",
    "TimeError",
    "book_for",
    "due_message",
    "parse_clock",
    "parse_duration",
    "parse_when",
]
