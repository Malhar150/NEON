"""Background workers: slow jobs run off the window's thread, one at a time, in order."""

from __future__ import annotations

import logging
import threading
import time

import pytest

from neon.gui.worker import BackgroundWorker, InlineWorker


def test_jobs_run_in_order_on_another_thread() -> None:
    worker = BackgroundWorker("test-worker")
    seen: list[tuple[int, str]] = []
    done = threading.Event()
    for number in range(5):
        worker.submit(lambda number=number: seen.append((number, threading.current_thread().name)))
    worker.submit(done.set)
    assert done.wait(5)
    assert [number for number, _ in seen] == [0, 1, 2, 3, 4]
    assert {name for _, name in seen} == {"test-worker"}
    worker.stop()
    assert worker.join(5)


def test_submit_never_waits_for_a_slow_job() -> None:
    worker = BackgroundWorker()
    release = threading.Event()
    finished = threading.Event()
    started = time.monotonic()
    worker.submit(lambda: release.wait(10))
    worker.submit(finished.set)
    assert time.monotonic() - started < 0.5
    assert worker.alive
    assert not finished.is_set()
    release.set()
    assert finished.wait(5)
    worker.stop()
    assert worker.join(5)


def test_a_failing_job_does_not_stop_the_worker(caplog: pytest.LogCaptureFixture) -> None:
    worker = BackgroundWorker()
    done = threading.Event()

    def broken() -> None:
        raise RuntimeError("boom")

    with caplog.at_level(logging.WARNING, logger="neon.gui.worker"):
        worker.submit(broken)
        worker.submit(done.set)
        assert done.wait(5)
    assert "A background job failed" in caplog.text
    worker.stop()


def test_stop_lets_the_current_job_finish_and_refuses_new_ones() -> None:
    worker = BackgroundWorker()
    release = threading.Event()
    ran: list[str] = []
    worker.submit(lambda: (release.wait(10), ran.append("first")))
    worker.stop()
    worker.stop()  # twice is fine
    worker.submit(lambda: ran.append("too late"))
    release.set()
    assert worker.join(5)
    assert ran == ["first"]
    assert not worker.alive


def test_a_worker_that_never_ran_stops_cleanly() -> None:
    worker = BackgroundWorker()
    assert not worker.alive
    worker.stop()
    assert worker.join(0.1)


def test_the_thread_is_a_daemon_so_closing_never_waits() -> None:
    worker = BackgroundWorker()
    release = threading.Event()
    worker.submit(lambda: release.wait(10))
    assert worker._thread is not None and worker._thread.daemon
    release.set()
    worker.stop()


def test_inline_worker_runs_jobs_immediately() -> None:
    worker = InlineWorker()
    ran: list[int] = []
    worker.submit(lambda: ran.append(1))
    assert ran == [1]
    assert worker.ran == 1
    worker.stop()
    worker.submit(lambda: ran.append(2))
    assert ran == [1]
