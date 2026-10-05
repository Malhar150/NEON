"""The glowing orb at the top of the window: its look in each state, as plain numbers.

:class:`Orb` turns a state and a moment in time into an :class:`OrbFrame`
(sizes, colours, ripples and arcs), easing smoothly from one state to the
next. :func:`render` turns a frame into simple shapes: filled circles from the
outer glow inwards, ring outlines and arcs, with every colour already mixed
against the background, because the window's canvas has no transparency.
Nothing here needs a display, so the animation is tested like any other code.

Sizes are fractions of the orb's space: 1.0 is the largest radius that fits.

* **idle**: cyan, breathing slowly.
* **listening**: green, ripples flowing outwards; it swells with your voice.
* **thinking**: violet, with arcs circling around it.
* **speaking**: amber, pulsing like speech, with soft waves.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TypeVar

from neon.gui.states import IDLE, LISTENING, SPEAKING, STATES, THINKING

RGB = tuple[int, int, int]
ShapeT = TypeVar("ShapeT", "Ring", "Arc")

WHITE: RGB = (255, 255, 255)
STATE_COLORS: dict[str, RGB] = {
    IDLE: (34, 211, 238),  # cyan
    LISTENING: (74, 222, 128),  # green
    THINKING: (167, 139, 250),  # violet
    SPEAKING: (251, 191, 36),  # amber
}
TRANSITION_SECONDS = 0.45
RIM = 0.3  # the outer part of the ball that fades into the glow
IDLE_PERIOD = 4.5  # seconds per breath


@dataclass(frozen=True)
class Ring:
    """A thin circle drawn over the glow (listening ripples, speaking waves)."""

    radius: float
    #: How much brighter than the glow beneath it, from 0 (invisible) to 1.
    alpha: float
    width: float = 0.012


@dataclass(frozen=True)
class Arc:
    """Part of a circle that travels around the orb while Neon is thinking."""

    radius: float
    start: float  # degrees, counter-clockwise from three o'clock
    extent: float  # degrees
    alpha: float
    width: float = 0.022


@dataclass(frozen=True)
class OrbFrame:
    """What the orb looks like at one moment."""

    color: RGB
    #: Radius of the bright ball.
    core_radius: float
    #: Where the glow around the ball fades out completely.
    glow_radius: float
    #: Brightness of the glow next to the ball, from 0 to 1.
    glow: float
    #: How close to white the middle of the ball is, from 0 to 1.
    shine: float
    rings: tuple[Ring, ...] = ()
    arcs: tuple[Arc, ...] = ()


@dataclass(frozen=True)
class Disc:
    """A filled circle. Drawn biggest first, they make the glow and the ball."""

    radius: float
    color: str
    #: Offset of the centre (the highlight sits a little up and to the left).
    dx: float = 0.0
    dy: float = 0.0


@dataclass(frozen=True)
class RingShape:
    radius: float
    width: float
    color: str


@dataclass(frozen=True)
class ArcShape:
    radius: float
    start: float
    extent: float
    width: float
    color: str


@dataclass(frozen=True)
class OrbDrawing:
    discs: tuple[Disc, ...]
    rings: tuple[RingShape, ...]
    arcs: tuple[ArcShape, ...]


class Orb:
    """The orb's animation: the current state, the transition to it, and the voice level."""

    def __init__(self, state: str = IDLE, *, now: float = 0.0) -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        self.state = state
        #: Smoothed loudness of the microphone, from 0 to 1.
        self.level = 0.0
        self._from: OrbFrame | None = None
        self._changed_at = now

    def set_state(self, state: str, now: float) -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        if state == self.state:
            return
        self._from = self.frame(now)  # start from exactly what is on screen
        self.state = state
        self._changed_at = now

    def feed_level(self, loudness: float) -> None:
        """Follow the microphone (0 to 1): rise quickly, fall back gently. Call once per frame."""
        loudness = min(1.0, max(0.0, loudness))
        speed = 0.55 if loudness > self.level else 0.12
        self.level += (loudness - self.level) * speed

    def transition(self, now: float) -> float:
        """How far the change to the current state has gone, from 0 to 1."""
        if self._from is None:
            return 1.0
        return min(1.0, max(0.0, (now - self._changed_at) / TRANSITION_SECONDS))

    def frame(self, now: float) -> OrbFrame:
        live = look(self.state, now, self.level)
        if self._from is None:
            return live
        progress = self.transition(now)
        if progress >= 1.0:
            self._from = None
            return live
        return blend(self._from, live, ease(progress))


def look(state: str, t: float, level: float = 0.0) -> OrbFrame:
    """The orb in ``state`` at time ``t`` (seconds), with the microphone at ``level``."""
    color = STATE_COLORS[state]
    if state == LISTENING:
        pulse = math.sin(2 * math.pi * t / 1.4)
        core = 0.45 * (1 + 0.03 * pulse + 0.16 * level)
        glow_radius = 0.9 + 0.06 * level
        rings = tuple(
            Ring(
                radius=core + 0.03 + (glow_radius - core - 0.03) * phase,
                alpha=ripple(phase, 0.6 * (0.65 + 0.35 * level)),
                width=0.012,
            )
            for phase in ((t / 1.8 + index / 3) % 1.0 for index in range(3))
        )
        return OrbFrame(color, core, glow_radius, 0.52 + 0.25 * level, 0.6, rings=rings)
    if state == THINKING:
        pulse = math.sin(2 * math.pi * t / 0.9)
        core = 0.42 * (1 + 0.025 * pulse)
        orbit = 0.6
        arcs = (
            Arc(orbit, (t * 150) % 360, 70, 0.95),
            Arc(orbit + 0.06, (200 - t * 105) % 360, 42, 0.7, 0.016),
            Arc(orbit - 0.04, (90 + t * 230) % 360, 24, 0.55, 0.014),
        )
        return OrbFrame(color, core, 0.86, 0.48 + 0.07 * pulse, 0.5, arcs=arcs)
    if state == SPEAKING:
        energy = speech_envelope(t)
        core = 0.44 * (1 + 0.1 * energy)
        rings = tuple(
            Ring(core + 0.03 + (0.92 - core - 0.03) * phase, ripple(phase, 0.42, fade=2.4), 0.012)
            for phase in ((t / 1.3 + index / 2) % 1.0 for index in range(2))
        )
        return OrbFrame(color, core, 0.86 + 0.06 * energy, 0.5 + 0.25 * energy, 0.62, rings=rings)
    breath = math.sin(2 * math.pi * t / IDLE_PERIOD)
    return OrbFrame(color, 0.43 * (1 + 0.035 * breath), 0.88 + 0.04 * breath, 0.42 + 0.1 * breath, 0.55)


def ripple(phase: float, strength: float, *, fade: float = 1.6) -> float:
    """Brightness of a ripple ``phase`` of the way out: it appears softly, then fades."""
    phase = min(1.0, max(0.0, phase))
    return strength * min(1.0, phase / 0.12) * (1 - phase) ** fade


def speech_envelope(t: float) -> float:
    """A syllable-like rhythm from 0 to 1, so the speaking orb seems to talk."""
    syllables = 0.6 * math.sin(2 * math.pi * 3.3 * t) + 0.4 * math.sin(2 * math.pi * 5.1 * t + 1.3)
    phrase = 0.55 + 0.45 * math.sin(2 * math.pi * 0.8 * t)
    return min(1.0, max(0.0, 0.5 + 0.5 * syllables * phrase))


def loudness(level: float, threshold: float = 0.01) -> float:
    """Microphone level (RMS, 0 to 1) on a 0-to-1 scale that suits the eye.

    Background noise well below the speech threshold shows as 0, and a loud
    voice (about 0.3) as 1, on a logarithmic scale like hearing itself.
    """
    floor = max(threshold / 2, 1e-5)
    top = max(0.3, floor * 10)
    if level <= floor:
        return 0.0
    return min(1.0, math.log10(level / floor) / math.log10(top / floor))


#: The level meter's range: about -66 dB (a whisper of noise) to -10 dB (a loud voice).
METER_FLOOR = 0.0005
METER_TOP = 0.3


def meter_position(level: float) -> float:
    """Where a microphone level (RMS, 0 to 1) sits on the level meter, from 0 to 1.

    The scale is logarithmic, like hearing, so a quiet laptop microphone still
    moves the bar visibly.
    """
    if level <= METER_FLOOR:
        return 0.0
    return min(1.0, math.log10(level / METER_FLOOR) / math.log10(METER_TOP / METER_FLOOR))


def blend(a: OrbFrame, b: OrbFrame, t: float) -> OrbFrame:
    """``a`` turning into ``b``: ``t`` = 0 is ``a``, 1 is ``b``. Ripples and arcs cross-fade."""
    t = min(1.0, max(0.0, t))
    return OrbFrame(
        color=mix(a.color, b.color, t),
        core_radius=_lerp(a.core_radius, b.core_radius, t),
        glow_radius=_lerp(a.glow_radius, b.glow_radius, t),
        glow=_lerp(a.glow, b.glow, t),
        shine=_lerp(a.shine, b.shine, t),
        rings=_fade(a.rings, 1 - t) + _fade(b.rings, t),
        arcs=_fade(a.arcs, 1 - t) + _fade(b.arcs, t),
    )


def _fade(shapes: tuple[ShapeT, ...], factor: float) -> tuple[ShapeT, ...]:
    """The same ripples or arcs, dimmed; the ones that vanish completely are left out."""
    if factor <= 0:
        return ()
    return tuple(replace(shape, alpha=shape.alpha * factor) for shape in shapes)


def ease(t: float) -> float:
    """Smooth start and end (ease-in-out)."""
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def render(
    frame: OrbFrame,
    background: RGB,
    *,
    glow_steps: int = 28,
    core_steps: int = 22,
) -> OrbDrawing:
    """Turn a frame into circles, rings and arcs with solid colours."""
    discs: list[Disc] = []
    core = max(0.01, frame.core_radius)
    glow_radius = max(core + 0.01, frame.glow_radius)

    # The glow: from the outer edge (exactly the background) in to the ball.
    for step in range(glow_steps):
        radius = glow_radius - (glow_radius - core) * step / glow_steps
        discs.append(Disc(radius, to_hex(glow_color(frame, radius, background))))

    # The ball: its edge starts where the glow is, so there is no hard outline, and it
    # gets brighter and whiter towards a highlight a little up and to the left.
    rim = mix(background, frame.color, frame.glow)
    hot = mix(frame.color, WHITE, frame.shine)
    for step in range(core_steps):
        depth = step / core_steps  # 0 at the rim, close to 1 in the middle
        radius = core * (1 - depth * 0.94)
        if depth < RIM:
            color = mix(rim, frame.color, (depth / RIM) ** 0.7)
        else:
            color = mix(frame.color, hot, ((depth - RIM) / (1 - RIM)) ** 1.4)
        offset = -0.16 * core * depth**1.3
        discs.append(Disc(radius, to_hex(color), offset, offset))

    rings = []
    for ring in frame.rings:
        if ring.alpha <= 0.01 or not 0 < ring.radius <= 1.0:
            continue
        under = glow_color(frame, ring.radius, background)
        bright = mix(frame.color, WHITE, 0.25)
        rings.append(RingShape(ring.radius, ring.width, to_hex(mix(under, bright, min(1.0, ring.alpha)))))

    arcs = []
    for arc in frame.arcs:
        if arc.alpha <= 0.01:
            continue
        under = glow_color(frame, arc.radius, background)
        bright = mix(frame.color, WHITE, 0.35)
        arcs.append(
            ArcShape(arc.radius, arc.start % 360, arc.extent, arc.width, to_hex(mix(under, bright, min(1.0, arc.alpha))))
        )
    return OrbDrawing(tuple(discs), tuple(rings), tuple(arcs))


def glow_color(frame: OrbFrame, radius: float, background: RGB) -> RGB:
    """The colour of the glow at ``radius``: it fades smoothly into the background."""
    core = frame.core_radius
    if radius <= core:
        return mix(background, frame.color, frame.glow)
    span = max(1e-6, frame.glow_radius - core)
    distance = min(1.0, (radius - core) / span)
    strength = frame.glow * (1 - distance) ** 2.2
    return mix(background, frame.color, strength)


def mix(a: RGB, b: RGB, t: float) -> RGB:
    """A colour between ``a`` (t = 0) and ``b`` (t = 1)."""
    t = min(1.0, max(0.0, t))
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def to_hex(color: RGB) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(min(255, max(0, int(channel))) for channel in color))


def from_hex(value: str) -> RGB:
    value = value.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"not a #rrggbb colour: {value!r}")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t
