"""The NEON window (``python cli.py --gui``): a glowing orb, the chat, and push-to-talk.

The window uses tkinter, which comes with Python, so it needs no extra
packages. Only ``window.py`` and ``app.py`` touch tkinter; everything else here
is plain Python and is tested without a display:

* ``assistant.py``: the conversation, the orb's state, the status line and
  the microphone button, with the slow work on background threads.
* ``states.py``: idle, listening, thinking and speaking, and the moves between them.
* ``orb.py``: what the orb looks like in each state, frame by frame.
* ``recording.py``: push-to-talk on top of the voice package (stop early, sound level).
* ``worker.py``: the background threads.
* ``wording.py`` and ``theme.py``: the window's sentences, colours and fonts.
"""

from neon.gui.assistant import Assistant, ChatMessage
from neon.gui.orb import Orb, OrbFrame
from neon.gui.states import IDLE, LISTENING, SPEAKING, STATES, THINKING, StateError, StateMachine
from neon.gui.worker import BackgroundWorker, InlineWorker

__all__ = [
    "IDLE",
    "LISTENING",
    "SPEAKING",
    "STATES",
    "THINKING",
    "Assistant",
    "BackgroundWorker",
    "ChatMessage",
    "InlineWorker",
    "Orb",
    "OrbFrame",
    "StateError",
    "StateMachine",
]
