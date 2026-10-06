"""The orb's animation, as numbers: no display needed."""

from __future__ import annotations

import math
import re

import pytest

from neon.gui import theme
from neon.gui.orb import (
    IDLE_PERIOD,
    METER_FLOOR,
    METER_TOP,
    STATE_COLORS,
    TRANSITION_SECONDS,
    Orb,
    OrbFrame,
    Ring,
    blend,
    ease,
    from_hex,
    glow_color,
    look,
    loudness,
    meter_position,
    mix,
    render,
    ripple,
    speech_envelope,
    to_hex,
)
from neon.gui.states import IDLE, LISTENING, SPEAKING, STATES, THINKING

BACKGROUND = from_hex(theme.BACKGROUND)
HEX = re.compile(r"^#[0-9a-f]{6}$")
TIMES = [index * 0.037 for index in range(400)]  # about 15 seconds


def color_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.dist(a, b)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("level", [0.0, 1.0])
def test_every_frame_fits_and_is_drawable(state: str, level: float) -> None:
    for t in TIMES:
        frame = look(state, t, level)
        assert 0.2 < frame.core_radius < frame.glow_radius <= 1.0
        assert 0.0 <= frame.glow <= 1.0
        assert 0.0 <= frame.shine <= 1.0
        for ring in frame.rings:
            assert frame.core_radius < ring.radius <= 1.0
            assert 0.0 <= ring.alpha <= 1.0
        for arc in frame.arcs:
            assert frame.core_radius < arc.radius <= 1.0
            assert 0 < arc.extent < 360
        drawing = render(frame, BACKGROUND)
        radii = [disc.radius for disc in drawing.discs]
        assert radii == sorted(radii, reverse=True)  # biggest first, so smaller ones stay visible
        for disc in drawing.discs:
            assert HEX.match(disc.color)
            assert disc.radius + math.hypot(disc.dx, disc.dy) <= frame.glow_radius + 1e-9
        for shape in (*drawing.rings, *drawing.arcs):
            assert HEX.match(shape.color)
            assert 0 < shape.radius <= 1.0


@pytest.mark.parametrize("state", STATES)
def test_the_glow_fades_exactly_into_the_background(state: str) -> None:
    drawing = render(look(state, 1.0), BACKGROUND)
    assert drawing.discs[0].color == theme.BACKGROUND


def test_each_state_has_its_own_colour() -> None:
    colors = [STATE_COLORS[state] for state in STATES]
    for index, first in enumerate(colors):
        for second in colors[index + 1 :]:
            assert color_distance(first, second) > 90
    for state in STATES:
        assert look(state, 0.0).color == STATE_COLORS[state]


def test_each_state_has_its_own_movement() -> None:
    assert not look(IDLE, 1.0).rings and not look(IDLE, 1.0).arcs
    assert len(look(LISTENING, 1.0).rings) == 3 and not look(LISTENING, 1.0).arcs
    assert len(look(THINKING, 1.0).arcs) == 3 and not look(THINKING, 1.0).rings
    assert len(look(SPEAKING, 1.0).rings) == 2 and not look(SPEAKING, 1.0).arcs


def test_idle_breathes_slowly_and_gently() -> None:
    sizes = [look(IDLE, t).core_radius for t in TIMES]
    assert max(sizes) / min(sizes) < 1.08  # gentle
    assert look(IDLE, 0.3).core_radius == pytest.approx(look(IDLE, 0.3 + IDLE_PERIOD).core_radius)
    steps = [abs(look(IDLE, t + 0.05).core_radius - look(IDLE, t).core_radius) for t in TIMES]
    assert max(steps) < 0.002  # slow: no visible jumps between frames


def test_listening_swells_with_the_voice() -> None:
    quiet = look(LISTENING, 2.0, 0.0)
    loud = look(LISTENING, 2.0, 1.0)
    assert loud.core_radius > quiet.core_radius * 1.1
    assert loud.glow > quiet.glow
    assert sum(ring.alpha for ring in loud.rings) > sum(ring.alpha for ring in quiet.rings)


def test_ripples_appear_softly_and_fade_out() -> None:
    assert ripple(0.0, 1.0) == 0.0
    assert ripple(1.0, 1.0) == 0.0
    assert ripple(0.12, 1.0) > 0.7
    assert ripple(0.5, 1.0) > ripple(0.8, 1.0)


def test_listening_ripples_flow_outwards() -> None:
    radii = [look(LISTENING, t).rings[0].radius for t in (0.1, 0.4, 0.8, 1.2)]
    assert radii == sorted(radii)
    assert radii[-1] - radii[0] > 0.2


def test_thinking_arcs_circle_around() -> None:
    before = [arc.start for arc in look(THINKING, 1.0).arcs]
    after = [arc.start for arc in look(THINKING, 1.1).arcs]
    assert all(a != b for a, b in zip(before, after))
    assert all(0 <= arc.start < 360 for arc in look(THINKING, 123.4).arcs)


def test_speaking_pulses_like_speech() -> None:
    values = [speech_envelope(t) for t in TIMES]
    assert all(0.0 <= value <= 1.0 for value in values)
    assert max(values) - min(values) > 0.6
    sizes = [look(SPEAKING, t).core_radius for t in TIMES]
    assert max(sizes) / min(sizes) > 1.05


def test_state_changes_ease_in_without_a_jump() -> None:
    orb = Orb(now=0.0)
    before = orb.frame(10.0)
    orb.set_state(THINKING, 10.0)
    assert orb.frame(10.0) == before  # nothing jumps at the moment of the change
    assert 0.0 <= orb.transition(10.0) < 0.01
    halfway = orb.frame(10.0 + TRANSITION_SECONDS / 2)
    idle, thinking = STATE_COLORS[IDLE], STATE_COLORS[THINKING]
    assert color_distance(halfway.color, idle) > 20 and color_distance(halfway.color, thinking) > 20
    assert halfway.arcs  # the arcs fade in
    done = orb.frame(10.0 + TRANSITION_SECONDS + 0.01)
    assert done == look(THINKING, 10.0 + TRANSITION_SECONDS + 0.01)
    assert orb.transition(11.0) == 1.0


def test_a_change_during_a_change_is_smooth_too() -> None:
    orb = Orb(now=0.0)
    orb.set_state(LISTENING, 1.0)
    middle = orb.frame(1.1)
    orb.set_state(THINKING, 1.1)
    assert orb.frame(1.1) == middle
    assert orb.frame(5.0) == look(THINKING, 5.0)


def test_setting_the_same_state_changes_nothing() -> None:
    orb = Orb(now=0.0)
    orb.set_state(IDLE, 3.0)
    assert orb.transition(3.0) == 1.0


def test_unknown_states_are_refused() -> None:
    with pytest.raises(ValueError):
        Orb("dancing")
    with pytest.raises(ValueError):
        Orb().set_state("dancing", 0.0)


def test_the_level_rises_fast_and_falls_slowly() -> None:
    orb = Orb()
    orb.feed_level(1.0)
    assert orb.level > 0.5
    orb.feed_level(0.0)
    assert orb.level > 0.4
    for _ in range(60):
        orb.feed_level(0.0)
    assert orb.level < 0.01
    orb.feed_level(7.0)  # out of range values are clamped
    assert orb.level <= 1.0


def test_loudness_scale() -> None:
    assert loudness(0.0) == 0.0
    assert loudness(0.004, 0.01) == 0.0  # background noise
    assert 0.0 < loudness(0.02, 0.01) < loudness(0.1, 0.01) < 1.0
    assert loudness(0.3, 0.01) == pytest.approx(1.0)
    assert loudness(0.9, 0.01) == 1.0
    assert loudness(0.05, 0.0) > 0.0  # a zero threshold does not break it


def test_blend_crossfades_ripples_and_arcs() -> None:
    a = OrbFrame((0, 0, 0), 0.3, 0.8, 0.2, 0.1, rings=(Ring(0.5, 1.0),))
    b = OrbFrame((200, 100, 50), 0.5, 0.9, 0.6, 0.5)
    middle = blend(a, b, 0.5)
    assert middle.color == (100, 50, 25)
    assert middle.core_radius == pytest.approx(0.4)
    assert middle.rings[0].alpha == pytest.approx(0.5)
    assert blend(a, b, 0.0) == replace_rings(a, 1.0)
    assert blend(a, b, 2.0).color == b.color  # clamped


def replace_rings(frame: OrbFrame, factor: float) -> OrbFrame:
    return OrbFrame(
        frame.color,
        frame.core_radius,
        frame.glow_radius,
        frame.glow,
        frame.shine,
        rings=tuple(Ring(ring.radius, ring.alpha * factor, ring.width) for ring in frame.rings),
    )


def test_faint_ripples_are_not_drawn() -> None:
    frame = OrbFrame((255, 0, 0), 0.3, 0.8, 0.5, 0.5, rings=(Ring(0.5, 0.0), Ring(0.6, 0.5), Ring(1.5, 0.9)))
    drawing = render(frame, BACKGROUND)
    assert [shape.radius for shape in drawing.rings] == [0.6]


def test_glow_colour_falls_off_with_distance() -> None:
    frame = look(IDLE, 0.0)
    near = glow_color(frame, frame.core_radius + 0.01, BACKGROUND)
    far = glow_color(frame, frame.glow_radius - 0.01, BACKGROUND)
    assert color_distance(near, BACKGROUND) > color_distance(far, BACKGROUND)
    assert glow_color(frame, 5.0, BACKGROUND) == BACKGROUND


def test_colour_helpers() -> None:
    assert to_hex((255, 0, 16)) == "#ff0010"
    assert to_hex((300, -5, 16)) == "#ff0010"  # clamped
    assert from_hex("#22d3ee") == (34, 211, 238)
    assert from_hex(to_hex((1, 2, 3))) == (1, 2, 3)
    with pytest.raises(ValueError):
        from_hex("#fff")
    assert mix((0, 0, 0), (100, 200, 50), 0.5) == (50, 100, 25)
    assert mix((0, 0, 0), (100, 200, 50), 3) == (100, 200, 50)
    assert ease(0) == 0 and ease(1) == 1 and ease(0.5) == 0.5
    assert ease(-1) == 0 and ease(2) == 1


def test_meter_position() -> None:
    assert meter_position(0.0) == 0.0
    assert meter_position(METER_FLOOR) == 0.0
    assert meter_position(METER_TOP) == 1.0
    assert meter_position(1.0) == 1.0
    quiet, normal = meter_position(0.002), meter_position(0.03)
    assert 0.2 < quiet < normal < 0.8  # a quiet laptop microphone still moves the bar
