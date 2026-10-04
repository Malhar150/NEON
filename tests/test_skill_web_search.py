from __future__ import annotations

from neon.skills import SkillRegistry


def test_web_search_reports_not_connected(registry: SkillRegistry) -> None:
    result = registry.execute("web_search", {"query": "  latest Python release  "})
    assert result.ok
    assert result.output.startswith(
        'Web search is not connected yet, so I could not search for "latest Python release".'
    )


def test_web_search_needs_a_query(registry: SkillRegistry) -> None:
    assert registry.execute("web_search", {"query": " "}).output == "Error: the search query is empty"
    assert not registry.execute("web_search", {}).ok


def test_web_search_is_described_as_a_stub(registry: SkillRegistry) -> None:
    skill = registry.get("web_search")
    assert skill is not None
    assert "not connected yet" in skill.description
