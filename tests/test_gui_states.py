"""The orb's state machine: idle, listening, thinking and speaking."""

from __future__ import annotations

import pytest

from neon.gui.states import IDLE, LISTENING, SPEAKING, STATES, THINKING, StateError, StateMachine


def test_starts_idle() -> None:
    machine = StateMachine()
    assert machine.state == IDLE
    assert machine.history == [IDLE]


def test_a_spoken_request() -> None:
    machine = StateMachine()
    for state in (LISTENING, THINKING, SPEAKING, IDLE):
        assert machine.go(state) is True
    assert machine.history == [IDLE, LISTENING, THINKING, SPEAKING, IDLE]


def test_a_typed_request_skips_listening() -> None:
    machine = StateMachine()
    machine.go(THINKING)
    machine.go(IDLE)  # no voice: straight back
    assert machine.history == [IDLE, THINKING, IDLE]


@pytest.mark.parametrize("state", STATES)
def test_idle_is_always_reachable(state: str) -> None:
    machine = StateMachine(state)
    assert machine.can_go(IDLE)
    machine.go(IDLE)
    assert machine.state == IDLE


@pytest.mark.parametrize("state", STATES)
def test_staying_put_is_allowed_and_not_a_change(state: str) -> None:
    machine = StateMachine(state)
    assert machine.go(state) is False
    assert machine.history == [state]


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (IDLE, SPEAKING),
        (LISTENING, SPEAKING),
        (THINKING, LISTENING),
        (SPEAKING, LISTENING),
        (SPEAKING, THINKING),
    ],
)
def test_moves_that_make_no_sense_are_refused(start: str, target: str) -> None:
    machine = StateMachine(start)
    assert not machine.can_go(target)
    with pytest.raises(StateError, match=f"cannot go from {start} to {target}"):
        machine.go(target)
    assert machine.state == start


def test_unknown_states() -> None:
    with pytest.raises(StateError):
        StateMachine("sleeping")
    machine = StateMachine()
    assert not machine.can_go("sleeping")
    with pytest.raises(StateError):
        machine.go("sleeping")
