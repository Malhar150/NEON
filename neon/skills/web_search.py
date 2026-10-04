"""Skill: web search (a stub until a real search provider is connected)."""

from __future__ import annotations

from neon.skills.registry import SkillError, skill


@skill(
    name="web_search",
    description=(
        "Search the web for current information (stub: not connected yet, so it "
        "returns a 'not connected' notice instead of results)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for."},
        },
        "required": ["query"],
    },
)
def web_search(query: str) -> str:
    query = query.strip()
    if not query:
        raise SkillError("the search query is empty")
    return (
        f'Web search is not connected yet, so I could not search for "{query}". '
        "No results are available; a real search provider will be added in a later version."
    )
