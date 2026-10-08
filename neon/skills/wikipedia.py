"""Skill: facts from Wikipedia (free, no account or key).

``wikipedia`` gives the short summary at the top of a Wikipedia article, so
Neon answers "who is ...", "what is ..." and "tell me about ..." from a real
source instead of from memory. For "capital of ..." and "population of ..." it
reads the exact figure (with its year) from Wikidata, Wikipedia's own table of
facts, and falls back to the summary when there is none. Every answer says it
came from Wikipedia. Without the internet, it says so plainly.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
from typing import Any

from neon.skills import _http
from neon.skills.registry import SkillError, skill

log = logging.getLogger(__name__)

SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/"
SEARCH_URL = "https://en.wikipedia.org/w/rest.php/v1/search/page"
WIKIDATA_URL = "https://www.wikidata.org/w/api.php"
MAX_SUMMARY_CHARS = 700

NO_INTERNET = (
    "I couldn't check Wikipedia because I couldn't reach it. "
    "Check that the computer is connected to the internet, then try again."
)
#: Wikidata properties: population (P1082) with its date (P585), and capital (P36).
POPULATION, CAPITAL, POINT_IN_TIME = "P1082", "P36", "P585"


class _Article:
    def __init__(self, title: str, extract: str, item: str, kind: str) -> None:
        self.title = title
        self.extract = extract
        self.item = item  # the Wikidata id ("Q668"), if any
        self.kind = kind  # "standard" or "disambiguation"


@skill(
    name="wikipedia",
    description=(
        "Look up facts on Wikipedia: a short summary about a person, place, thing, event or idea "
        "('who is ...', 'what is ...', 'tell me about ...'), or the exact capital or population of a "
        "country or city. Use it for facts instead of guessing, and say the answer is from Wikipedia."
    ),
    parameters={
        "type": "object",
        "properties": {
            "topic": {
                "type": "string",
                "description": "The article to look up, as a name: e.g. 'Narendra Modi', 'Eiffel Tower', 'Japan'.",
            },
            "detail": {
                "type": "string",
                "enum": ["summary", "population", "capital"],
                "description": "What to give: the summary (default), or the population or capital of a place.",
            },
        },
        "required": ["topic"],
    },
)
def wikipedia(topic: str, detail: str = "summary") -> str:
    topic = clean_topic(topic)
    if not topic:
        raise SkillError("What should I look up on Wikipedia?")
    try:
        article = find_article(topic)
        if article is None:
            raise SkillError(f'I couldn\'t find a Wikipedia article about "{topic}". Try other words.')
        if article.kind == "disambiguation":
            return (
                f'"{article.title}" can mean several things on Wikipedia. '
                "Which one do you mean? Add a word or two, for example the country or what it is."
            )
        if detail in ("population", "capital") and article.item:
            fact = _wikidata_fact(article, detail)
            if fact:
                return fact
        return f"From Wikipedia ({article.title}): {shorten(article.extract)}"
    except _http.Unavailable as exc:
        log.warning("Wikipedia could not be reached: %s", exc, exc_info=True)
        raise SkillError(NO_INTERNET) from None
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        log.warning("Wikipedia sent something unexpected: %r", exc, exc_info=True)
        raise SkillError("Wikipedia sent an answer I couldn't read. Please try again later.") from None


def clean_topic(topic: str) -> str:
    """ "Narendra Modi?" -> "Narendra Modi"; quotes, "wikipedia" and a trailing "please" are removed."""
    text = " ".join(topic.replace("’", "'").split()).strip(" .,!?\"'")
    text = re.sub(r"\s+(?:on|from|in)\s+wikipedia$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^wikipedia\s+(?:for|about)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^the\s+(?=\w)", "", text, flags=re.IGNORECASE)
    return text[:200].strip()


def find_article(topic: str) -> _Article | None:
    """The article titled ``topic``, or else the best search match. None when there is none."""
    article = _summary(topic)
    if article is not None:
        return article
    query = urllib.parse.urlencode({"q": topic, "limit": 1})
    data = _http.get_json(f"{SEARCH_URL}?{query}")
    pages = [page for page in (data.get("pages") or []) if isinstance(page, dict) and page.get("key")]
    if not pages:
        return None
    return _summary(str(pages[0]["key"]))


def _summary(title: str) -> _Article | None:
    path = urllib.parse.quote(title.replace(" ", "_"), safe="")
    try:
        data = _http.get_json(f"{SUMMARY_URL}{path}?redirect=true")
    except _http.NotFound:
        return None
    extract = " ".join(str(data.get("extract") or "").split())
    kind = str(data.get("type") or "standard")
    if not extract and kind != "disambiguation":
        return None
    return _Article(str(data.get("title") or title), extract, str(data.get("wikibase_item") or ""), kind)


def shorten(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    """At most ``limit`` characters, cut at the end of a sentence where possible."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end > limit // 3:
        return cut[: end + 1]
    return cut.rsplit(" ", 1)[0] + "…"


def _wikidata_fact(article: _Article, detail: str) -> str | None:
    claims = _claims(article.item)
    if detail == "population":
        found = _latest_population(claims.get(POPULATION) or [])
        if found is None:
            return None
        people, year = found
        when = f" in {year}" if year else ""
        return (
            f"The population of {article.title} was about {_people(people)}{when} "
            f"(from Wikipedia's facts on Wikidata). Newer counts may differ."
        )
    capitals = [_entity_id(claim) for claim in _best(claims.get(CAPITAL) or [])]
    names = [name for name in (_label(item) for item in capitals if item) if name]
    if not names:
        return None
    joined = " and ".join(names)
    verb = "are" if len(names) > 1 else "is"
    return f"The capital of {article.title} {verb} {joined} (from Wikipedia's facts on Wikidata)."


def _claims(item: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"action": "wbgetentities", "ids": item, "props": "claims", "format": "json"})
    data = _http.get_json(f"{WIKIDATA_URL}?{query}")
    return dict(data["entities"][item].get("claims") or {})


def _label(item: str) -> str:
    query = urllib.parse.urlencode(
        {"action": "wbgetentities", "ids": item, "props": "labels", "languages": "en", "format": "json"}
    )
    data = _http.get_json(f"{WIKIDATA_URL}?{query}")
    return str(data["entities"][item]["labels"]["en"]["value"])


def _best(claims: list[Any]) -> list[dict[str, Any]]:
    """The claims Wikidata marks as preferred, or else the normal ones (never deprecated)."""
    usable = [claim for claim in claims if isinstance(claim, dict) and claim.get("rank") != "deprecated"]
    preferred = [claim for claim in usable if claim.get("rank") == "preferred"]
    return preferred or usable


def _entity_id(claim: dict[str, Any]) -> str:
    value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
    return str(value.get("id") or "") if isinstance(value, dict) else ""


def _latest_population(claims: list[Any]) -> tuple[float, str] | None:
    """The newest population figure and its year."""
    found: list[tuple[str, float]] = []
    for claim in _best(claims):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if not isinstance(value, dict):
            continue
        try:
            people = float(str(value.get("amount", "")).lstrip("+"))
        except ValueError:
            continue
        year = ""
        for qualifier in (claim.get("qualifiers") or {}).get(POINT_IN_TIME) or []:
            time = str(qualifier.get("datavalue", {}).get("value", {}).get("time", ""))
            match = re.match(r"[+-]?(\d{4})", time)
            if match:
                year = match.group(1)
        found.append((year, people))
    if not found:
        return None
    year, people = max(found, key=lambda pair: pair[0])  # the newest year ("" sorts first)
    return people, year


def _people(count: float) -> str:
    """ "1.43 billion", "21.3 million", "312,000"."""
    for size, word in ((1e9, "billion"), (1e6, "million")):
        if count >= size:
            return f"{count / size:.3g} {word}"
    return f"{round(count):,}"
