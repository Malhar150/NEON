"""Background workers: slow jobs run off the window's thread, one at a time, in order."""

from __future__ import annotations

import logging
import queue
import threading
from typing import Callable, Protocol

log = logging.getLogger(__name__)

Job = Callable[[], None]


class Worker(Protocol):
    """Something that runs jobs: :class:`BackgroundWorker`, or :class:`InlineWorker` in tests."""

    def submit(self, job: Job) -> None: ...

    def stop(self) -> None: ...


class BackgroundWorker:
    """Runs jobs one after another on a daemon thread.

    A job must not raise (wrap it if it can); if one does anyway, the error is
    logged and the worker carries on with the next job. The thread is started
    by the first :meth:`submit`, and it is a daemon thread, so closing the
    window never waits for a slow model or a long download.
    """

    def __init__(self, name: str = "neon-worker") -> None:
        self.name = name
        self._jobs: queue.SimpleQueue[Job | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stopped = False

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def submit(self, job: Job) -> None:
        with self._lock:
            if self._stopped:
                return
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)
                self._thread.start()
            self._jobs.put(job)

    def stop(self) -> None:
        """Accept no more jobs. The current job (if any) finishes, then the thread ends."""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            if self._thread is not None:
                self._jobs.put(None)

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the thread to end (tests only). Returns True when it has."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception:  # noqa: BLE001 - one bad job must not stop the worker
                log.warning("A background job failed", exc_info=True)


class InlineWorker:
    """Runs each job immediately on the caller's thread. Makes tests deterministic."""

    def __init__(self, name: str = "inline") -> None:
        self.name = name
        self.stopped = False
        #: How many jobs have run.
        self.ran = 0

    def submit(self, job: Job) -> None:
        if self.stopped:
            return
        self.ran += 1
        job()

    def stop(self) -> None:
        self.stopped = True
