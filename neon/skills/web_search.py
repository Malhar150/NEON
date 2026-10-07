"""Skill: search the internet with DuckDuckGo (the free ``ddgs`` package, no account or key).

It returns the top few results (title, a short snippet and the address), so
the model can answer from them and name its source. It needs the internet;
without it, it says so plainly. Opening a search in the browser is a
different skill (``search_in_browser``).
"""

from __future__ import annotations

import logging
from typing import Any

from neon.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

MAX_RESULTS = 5
TIMEOUT_SECONDS = 10
MAX_SNIPPET = 300

NO_INTERNET = (
    "I couldn't search the web just now: the search site didn't answer. Check that the computer is "
    "connected to the internet, then try again."
)
BUSY = "The search site is busy right now. Please try again in a minute."


class SearchUnavailable(Exception):
    """The search could not be done (no internet, the site is busy, the package is missing)."""


def run_search(query: str, max_results: int = MAX_RESULTS) -> list[dict[str, Any]]:
    """Search with ddgs and return its results (dicts with title, href and body). Tests replace this.

    Raises :class:`SearchUnavailable` with a plain sentence when the search can't be done.
    Returns an empty list when the search worked but found nothing.
    """
    try:
        from ddgs import DDGS
        from ddgs.exceptions import DDGSException, RatelimitException
    except ImportError:
        raise SearchUnavailable(_missing_package()) from None
    try:
        return list(DDGS(timeout=TIMEOUT_SECONDS).text(query, max_results=max_results))
    except RatelimitException as exc:
        log.warning("Web search was rate limited: %s", exc, exc_info=True)
        raise SearchUnavailable(BUSY) from None
    except DDGSException as exc:
        if "no results" in str(exc).lower():
            return []
        log.warning("Web search failed: %s", exc, exc_info=True)
        raise SearchUnavailable(NO_INTERNET) from None
    except Exception as exc:  # noqa: BLE001 - network errors from the HTTP library underneath
        log.warning("Web search failed", exc_info=True)
        raise SearchUnavailable(NO_INTERNET) from exc


def _missing_package() -> str:
    from neon.gui.wording import install_command

    return f"Web search needs the ddgs package. In the NEON folder, run: {install_command('voice')}"


@skill(
    name="web_search",
    description=(
        "Search the internet for facts that may have changed or that you don't know: news, prices, "
        "sports scores, recent events, opening hours. Returns the top results with a title, a short "
        "snippet and the web address. Answer from them and say which website the answer came from. "
        "For the weather use get_weather. To open search results in the user's browser, use "
        "search_in_browser instead."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for, in a few words."},
        },
        "required": ["query"],
    },
)
def web_search(query: str) -> str:
    query = " ".join(query.split())
    if not query:
        raise SkillError("What should I search the web for?")
    try:
        results = run_search(query)
    except SearchUnavailable as exc:
        raise SkillError(str(exc)) from None
    lines: list[str] = []
    for item in results[:MAX_RESULTS]:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split())
        link = str(item.get("href") or item.get("url") or "").strip()
        snippet = " ".join(str(item.get("body") or item.get("snippet") or "").split())
        if len(snippet) > MAX_SNIPPET:
            snippet = snippet[: MAX_SNIPPET - 1].rsplit(" ", 1)[0] + "…"
        if not (title or snippet):
            continue
        entry = f"{len(lines) + 1}. {title or link}"
        if snippet:
            entry += f"\n   {snippet}"
        if link:
            entry += f"\n   Source: {link}"
        lines.append(entry)
    if not lines:
        return f'I searched the web for "{query}" but found nothing. Try other words.'
    return f'Web results for "{query}":\n' + "\n".join(lines)
