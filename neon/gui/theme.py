"""Colours, fonts and sizes of the window (dark, with neon accents)."""

from __future__ import annotations

from neon.gui.orb import STATE_COLORS, from_hex, mix, to_hex
from neon.gui.states import IDLE, LISTENING

BACKGROUND = "#070b14"
SURFACE = "#111827"  # Neon's chat bubbles
SURFACE_RAISED = "#151d2e"  # the message box and the mic button
BORDER = "#222c3f"
SELECTION = "#1e4b66"

TEXT = "#e8edf6"
TEXT_DIM = "#97a3b8"
TEXT_FAINT = "#5c687d"

ACCENT = to_hex(STATE_COLORS[IDLE])
ACCENT_SOFT = to_hex(mix(from_hex(BACKGROUND), STATE_COLORS[IDLE], 0.55))
USER_BUBBLE = "#123247"
USER_TEXT = "#e9f9ff"
INFO_TEXT = "#8fb8cc"
ERROR_BUBBLE = "#2a1418"
ERROR_BORDER = "#5b2530"
ERROR_TEXT = "#fda4af"
LISTENING_FILL = to_hex(mix(from_hex(BACKGROUND), STATE_COLORS[LISTENING], 0.85))
# The level meter under the status line while listening.
YES_FILL = ACCENT  # the Yes button of a question
YES_TEXT = BACKGROUND
YES_HOVER = to_hex(mix(from_hex(ACCENT), (255, 255, 255), 0.25))
NO_FILL = SURFACE_RAISED
NO_HOVER = BORDER
METER_TRACK = BORDER
METER_QUIET = TEXT_FAINT  # below the speech threshold
METER_SPEECH = to_hex(STATE_COLORS[LISTENING])  # loud enough to count as speech
METER_MARK = TEXT_DIM  # the speech threshold

#: Tried in order; the first one installed is used.
FONT_FAMILIES = (
    "Segoe UI",  # Windows
    "SF Pro Text",  # macOS
    "Helvetica Neue",
    "Inter",
    "Noto Sans",
    "Ubuntu",
    "DejaVu Sans",
    "Liberation Sans",
    "Arial",
)
# Font sizes in points (they follow the display's scaling on their own).
BODY_SIZE = 11
SMALL_SIZE = 9
STATUS_SIZE = 10
TITLE_SIZE = 13

# Sizes in pixels at 100% display scaling (multiplied by the window's scale).
WINDOW_WIDTH = 460
WINDOW_HEIGHT = 720
MIN_WIDTH = 360
MIN_HEIGHT = 520
ORB_HEIGHT = 250
SIDE_MARGIN = 18


def status_color(state: str, tone: str) -> str:
    """The status line's colour: tinted by the orb's state, red-ish for problems."""
    if tone == "error":
        return ERROR_TEXT
    if tone == "info":
        return INFO_TEXT
    if state == IDLE:
        return TEXT_DIM
    return to_hex(mix(from_hex(TEXT_DIM), STATE_COLORS[state], 0.6))
