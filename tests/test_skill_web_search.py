from __future__ import annotations

from neon.skills import SkillRegistry


def test_web_search_says_plainly_that_it_is_not_set_up(registry: SkillRegistry) -> None:
    result = registry.execute("web_search", {"query": "  latest   Python release  "})
    assert not result.ok  # nothing was searched, so it never counts as a success
    assert result.output == (
        "Error: Web search isn't set up yet, so I couldn't search for \"latest Python release\", "
        "and nothing else was done."
    )


def test_web_search_needs_a_query(registry: SkillRegistry) -> None:
    assert not registry.execute("web_search", {"query": " "}).ok
    assert not registry.execute("web_search", {}).ok


def test_web_search_is_described_as_not_set_up(registry: SkillRegistry) -> None:
    skill = registry.get("web_search")
    assert skill is not None
    assert "Not set up yet" in skill.description
    assert "Never use it to open apps" in skill.description
    assert "use search_in_browser instead" in skill.description
    assert not skill.action
