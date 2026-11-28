"""Skills declared with confirm=... only run after the user says yes."""

from __future__ import annotations

import pytest

from neon.skills.registry import SkillDefinitionError, SkillRegistry, skill

ran: list[str] = []


@skill(
    name="nuke",
    description="Do something drastic.",
    parameters={"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    confirm=lambda args: f"Really nuke {args['target']}?",
)
def nuke(target: str) -> str:
    ran.append(target)
    return f"nuked {target}"


@skill(name="plain", description="Harmless.", confirm=True)
def plain() -> str:
    return "done"


@pytest.fixture(autouse=True)
def _reset() -> None:
    ran.clear()


def make(confirm=None) -> SkillRegistry:
    registry = SkillRegistry(confirm=confirm)
    registry.register(nuke)
    registry.register(plain)
    return registry


def test_runs_after_yes_and_shows_the_question() -> None:
    questions: list[str] = []
    registry = make(lambda question: questions.append(question) or True)
    result = registry.execute("nuke", {"target": "the moon"})
    assert result.ok and result.output == "nuked the moon"
    assert questions == ["Really nuke the moon?"]


def test_no_means_no() -> None:
    result = make(lambda question: False).execute("nuke", {"target": "x"})
    assert not result.ok and "declined" in result.output
    assert ran == []


def test_without_a_confirmer_the_skill_is_refused() -> None:
    result = make().execute("nuke", {"target": "x"})
    assert not result.ok and "confirmation" in result.output
    assert ran == []


def test_a_failing_confirmer_counts_as_no() -> None:
    def broken(question: str) -> bool:
        raise RuntimeError("mic unplugged")

    result = make(broken).execute("nuke", {"target": "x"})
    assert not result.ok and "mic unplugged" in result.output
    assert ran == []


def test_invalid_arguments_are_reported_before_asking() -> None:
    asked: list[str] = []
    result = make(lambda q: asked.append(q) or True).execute("nuke", {})
    assert not result.ok and "missing required" in result.output
    assert asked == []


def test_generic_question_when_confirm_is_true() -> None:
    asked: list[str] = []
    make(lambda q: asked.append(q) or True).execute("plain")
    assert asked == ["Run plain()?"]


def test_bad_confirm_values_are_rejected() -> None:
    with pytest.raises(SkillDefinitionError):
        skill(name="x", description="x", confirm="  ")
    with pytest.raises(SkillDefinitionError):
        skill(name="x", description="x", confirm=42)
