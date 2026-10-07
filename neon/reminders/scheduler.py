"""Making reminders go off while Neon runs.

:class:`ReminderScheduler` checks the :class:`~neon.reminders.book.ReminderBook`
about once a second on a background (daemon) thread. Each reminder that is due
is taken out of the book and handed, as a plain sentence, to ``on_due``: the
terminal prints it (and speaks it in voice mode), and the window shows it in
the chat, plays a sound and reads it aloud.

Reminders only go off while Neon is open. One that came due while Neon was
closed (or the computer was asleep) goes off at the next start, saying that it
is late. The clock is passed in, so tests move time on by hand instead of
sleeping.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

from neon.reminders.book import ALARM, TIMER, Reminder, ReminderBook
from neon.reminders.timeparse import clock_text, describe_duration, describe_time, now

log = logging.getLogger(__name__)

#: How often the scheduler looks for reminders that are due, in seconds.
CHECK_SECONDS = 1.0
#: A reminder that goes off more than this after it was due says that it is late.
LATE_AFTER = timedelta(minutes=1)

OnDue = Callable[[str, Reminder], None]


def due_message(reminder: Reminder, current: datetime, *, late: bool = False) -> str:
    """What Neon says when a reminder goes off: "Reminder: drink water."."""
    text = reminder.text.strip().rstrip(".!")
    if reminder.kind == TIMER:
        length = describe_duration(timedelta(seconds=reminder.seconds)) if reminder.seconds else ""
        what = f"timer for {length}" if length else "timer"
        message = f"Time's up! Your {what} ({text}) is done." if text else f"Time's up! Your {what} is done."
    elif reminder.kind == ALARM:
        message = f"Alarm: it's {clock_text(reminder.due)}" + (f" ({text})." if text else ".")
    else:
        message = f"Reminder: {text}." if text else "Reminder!"
    if late:
        message = f"Sorry, this one is late (it was due at {describe_time(reminder.due, current)}). {message}"
    return message


class ReminderScheduler:
    """Fires due reminders through ``on_due`` while Neon is open."""

    def __init__(
        self,
        book: ReminderBook,
        on_due: OnDue,
        *,
        clock: Callable[[], datetime] = now,
        interval: float = CHECK_SECONDS,
        late_after: timedelta = LATE_AFTER,
    ) -> None:
        self.book = book
        self.on_due = on_due
        self.clock = clock
        self.interval = interval
        self.late_after = late_after
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check(self) -> list[str]:
        """Fire every reminder that is due now. Returns what was said (tests use it)."""
        current = self.clock()
        said: list[str] = []
        try:
            due = self.book.pop_due(current)
        except Exception:  # noqa: BLE001 - a damaged file must not stop the scheduler
            log.error("Could not read the reminders", exc_info=True)
            return said
        for reminder in due:
            message = due_message(reminder, current, late=current - reminder.due > self.late_after)
            log.info("Reminder %s went off: %s", reminder.id, message)
            said.append(message)
            try:
                self.on_due(message, reminder)
            except Exception:  # noqa: BLE001 - one broken alert must not stop the others
                log.error("Could not show a reminder", exc_info=True)
        return said

    def start(self) -> None:
        """Check now (late reminders go off straight away), then about once a second until :meth:`stop`."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="neon-reminders", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the thread to end (tests only). Returns True when it has."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.check()
            if self._stop.wait(self.interval):
                return
