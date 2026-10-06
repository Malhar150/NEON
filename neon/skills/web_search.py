"""Skill: web search (not set up yet: it always says so, and never returns results)."""

from __future__ import annotations

from neon.skills.registry import SkillError, skill

NOT_SET_UP = "Web search isn't set up yet, so I couldn't search{about}, and nothing else was done."


@skill(
    name="web_search",
    description=(
        "Search the web and read the results. Not set up yet: it only reports that web search is "
        "unavailable. To show the user search results in their browser, use search_in_browser instead. "
        "Never use it to open apps or do anything else."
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
    query = " ".join(query.split())
    raise SkillError(NOT_SET_UP.format(about=f' for "{query}"' if query else ""))
