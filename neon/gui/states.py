"""The four states of the window's orb, and the moves allowed between them.

* idle -> listening -> thinking -> speaking -> idle: a spoken request.
* idle -> thinking: a typed request.
* any state -> idle: the turn is over (no voice, nothing heard, or an error).
"""

from __future__ import annotations

IDLE = "idle"
LISTENING = "listening"
THINKING = "thinking"
SPEAKING = "speaking"
STATES = (IDLE, LISTENING, THINKING, SPEAKING)

TRANSITIONS: dict[str, frozenset[str]] = {
    IDLE: frozenset({LISTENING, THINKING}),
    LISTENING: frozenset({THINKING}),
    THINKING: frozenset({SPEAKING}),
    SPEAKING: frozenset(),
}


class StateError(ValueError):
    """A move between states that the state machine does not allow."""


class StateMachine:
    """Tracks the current state and refuses moves that make no sense."""

    def __init__(self, state: str = IDLE) -> None:
        if state not in STATES:
            raise StateError(f"unknown state {state!r}")
        self.state = state
        #: Every state entered so far, starting with the first one.
        self.history: list[str] = [state]

    def can_go(self, state: str) -> bool:
        """Staying put and going back to idle are always allowed."""
        if state not in STATES:
            return False
        return state in (self.state, IDLE) or state in TRANSITIONS[self.state]

    def go(self, state: str) -> bool:
        """Move to ``state``. Returns True when the state changed.

        Raises :class:`StateError` for a move that is not allowed.
        """
        if not self.can_go(state):
            raise StateError(f"cannot go from {self.state} to {state}")
        if state == self.state:
            return False
        self.state = state
        self.history.append(state)
        return True
