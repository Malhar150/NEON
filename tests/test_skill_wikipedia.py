"""The Wikipedia skill with a fake Wikipedia and Wikidata (the tests never use the internet)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from neon.skills import SkillRegistry, _http
from neon.skills import wikipedia as module

MODI = {"type": "standard", "title": "Narendra Modi", "wikibase_item": "Q1058",
        "extract": "Narendra Damodardas Modi is an Indian politician who has served as the prime minister of India "
                   "since 2014."}  # fmt: skip
INDIA = {"type": "standard", "title": "India", "wikibase_item": "Q668", "extract": "India is a country in South Asia."}
MERCURY = {"type": "disambiguation", "title": "Mercury", "extract": "Mercury usually refers to:"}
INDIA_CLAIMS = {
    "P1082": [
        {"rank": "normal", "mainsnak": {"datavalue": {"value": {"amount": "+1210854977", "unit": "1"}}},
         "qualifiers": {"P585": [{"datavalue": {"value": {"time": "+2011-03-01T00:00:00Z"}}}]}},
        {"rank": "preferred", "mainsnak": {"datavalue": {"value": {"amount": "+1428627663", "unit": "1"}}},
         "qualifiers": {"P585": [{"datavalue": {"value": {"time": "+2023-00-00T00:00:00Z"}}}]}},
        {"rank": "deprecated", "mainsnak": {"datavalue": {"value": {"amount": "+5", "unit": "1"}}}},
    ],
    "P36": [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"entity-type": "item", "id": "Q987"}}}}],
}  # fmt: skip


class FakeWikipedia:
    """Answers summary, search and Wikidata requests, and records them."""

    def __init__(self) -> None:
        self.articles: dict[str, Any] = {"Narendra_Modi": MODI, "India": INDIA, "Mercury": MERCURY}
        self.search: dict[str, str] = {"narendra modi": "Narendra_Modi", "the prime minister": "Narendra_Modi"}
        self.claims: dict[str, Any] = {"Q668": INDIA_CLAIMS}
        self.labels = {"Q987": "New Delhi"}
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float = 8.0) -> Any:
        self.urls.append(url)
        parts = urlsplit(url)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        if url.startswith(module.SUMMARY_URL):
            title = unquote(parts.path.rsplit("/", 1)[1])
            title = title[:1].upper() + title[1:]  # Wikipedia capitalizes the first letter
            if title not in self.articles:
                raise _http.NotFound(url)
            return self.articles[title]
        if url.startswith(module.SEARCH_URL):
            key = self.search.get(query["q"].lower())
            return {"pages": [{"key": key, "title": key.replace("_", " ")}] if key else []}
        assert url.startswith(module.WIKIDATA_URL)
        item = query["ids"]
        if query["props"] == "claims":
            return {"entities": {item: {"claims": self.claims.get(item, {})}}}
        return {"entities": {item: {"labels": {"en": {"language": "en", "value": self.labels[item]}}}}}


@pytest.fixture
def wiki(monkeypatch: pytest.MonkeyPatch) -> FakeWikipedia:
    fake = FakeWikipedia()
    monkeypatch.setattr(_http, "get_json", fake)
    return fake


def test_summary(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "Narendra Modi"})
    assert result.ok
    assert result.output == (
        "From Wikipedia (Narendra Modi): Narendra Damodardas Modi is an Indian politician who has served as the "
        "prime minister of India since 2014."
    )
    assert wiki.urls == [f"{module.SUMMARY_URL}Narendra_Modi?redirect=true"]
    assert not registry.get("wikipedia").action  # type: ignore[union-attr]


def test_a_lowercase_name_is_found_by_searching(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "narendra modi?"})
    assert result.output.startswith("From Wikipedia (Narendra Modi):")
    assert wiki.urls[1].startswith(module.SEARCH_URL)


def test_nothing_found(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "Blorpville"})
    assert result.output == 'Error: I couldn\'t find a Wikipedia article about "Blorpville". Try other words.'


def test_several_meanings(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "mercury"})
    assert result.output.startswith('"Mercury" can mean several things on Wikipedia. Which one do you mean?')


def test_population_from_wikidata(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "India", "detail": "population"})
    assert result.output == (
        "The population of India was about 1.43 billion in 2023 (from Wikipedia's facts on Wikidata). "
        "Newer counts may differ."
    )


def test_capital_from_wikidata(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    result = registry.execute("wikipedia", {"topic": "the India", "detail": "capital"})
    assert result.output == "The capital of India is New Delhi (from Wikipedia's facts on Wikidata)."


def test_no_wikidata_fact_gives_the_summary(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    wiki.claims = {}
    result = registry.execute("wikipedia", {"topic": "India", "detail": "capital"})
    assert result.output == "From Wikipedia (India): India is a country in South Asia."


def test_a_long_summary_is_cut_at_a_sentence(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    wiki.articles["India"] = {**INDIA, "extract": "India is big. " * 100}
    output = registry.execute("wikipedia", {"topic": "India"}).output
    assert len(output) < module.MAX_SUMMARY_CHARS + 40
    assert output.endswith("India is big.")


def test_no_internet(registry: SkillRegistry) -> None:
    result = registry.execute("wikipedia", {"topic": "India"})
    assert not result.ok
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_an_odd_answer(registry: SkillRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_http, "get_json", lambda url, timeout=8.0: ["odd"])
    result = registry.execute("wikipedia", {"topic": "India"})
    assert result.output == "Error: Wikipedia sent an answer I couldn't read. Please try again later."


def test_an_empty_topic(registry: SkillRegistry, wiki: FakeWikipedia) -> None:
    assert registry.execute("wikipedia", {"topic": " ? "}).output == "Error: What should I look up on Wikipedia?"


@pytest.mark.parametrize(
    ("said", "topic"),
    [("Narendra Modi?", "Narendra Modi"), ('"Taj Mahal"', "Taj Mahal"), ("black holes on wikipedia", "black holes"),
     ("the Eiffel Tower", "Eiffel Tower"), ("wikipedia about Pune", "Pune")],
)  # fmt: skip
def test_clean_topic(said: str, topic: str) -> None:
    assert module.clean_topic(said) == topic
