"""The web_search skill with a fake search engine (the tests never use the internet)."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from neon.skills import SkillRegistry
from neon.skills import web_search as module

#: The real function (conftest.py replaces it in every test, so that no test uses the internet).
REAL_RUN_SEARCH = module.run_search
RESULTS = [
    {
        "title": "Python 3.14 released",
        "href": "https://www.python.org/downloads/release/python-3140/",
        "body": "Python 3.14.0 is the newest major release of the Python programming language.",
    },
    {
        "title": "What's new in Python 3.14",
        "href": "https://docs.python.org/3/whatsnew/3.14.html",
        "body": "  An  overview. ",
    },
    {"title": "", "href": "https://example.com/empty", "body": ""},  # nothing to show: skipped
    "not a result",
]


@pytest.fixture
def searches(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Make run_search answer with RESULTS and record what was searched."""
    asked: list[tuple[str, int]] = []

    def fake(query: str, max_results: int = 5) -> list[Any]:
        asked.append((query, max_results))
        return list(RESULTS)

    monkeypatch.setattr(module, "run_search", fake)
    return asked


def test_results_have_title_snippet_and_source(registry: SkillRegistry, searches: list[tuple[str, int]]) -> None:
    result = registry.execute("web_search", {"query": "  python   3.14 release "})
    assert result.ok
    assert searches == [("python 3.14 release", 5)]
    assert result.output == (
        'Web results for "python 3.14 release":\n'
        "1. Python 3.14 released\n"
        "   Python 3.14.0 is the newest major release of the Python programming language.\n"
        "   Source: https://www.python.org/downloads/release/python-3140/\n"
        "2. What's new in Python 3.14\n"
        "   An overview.\n"
        "   Source: https://docs.python.org/3/whatsnew/3.14.html"
    )


def test_long_snippets_are_shortened(registry: SkillRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    long = "word " * 200
    monkeypatch.setattr(module, "run_search", lambda query, max_results=5: [{"title": "T", "href": "u", "body": long}])
    output = registry.execute("web_search", {"query": "x"}).output
    snippet = output.splitlines()[2].strip()
    assert snippet.endswith("…")
    assert len(snippet) <= module.MAX_SNIPPET


def test_nothing_found(registry: SkillRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "run_search", lambda query, max_results=5: [])
    result = registry.execute("web_search", {"query": "zzqqxx"})
    assert result.ok
    assert result.output == 'I searched the web for "zzqqxx" but found nothing. Try other words.'


def test_no_internet_is_one_plain_sentence(registry: SkillRegistry) -> None:
    result = registry.execute("web_search", {"query": "latest news"})  # conftest: the internet is "down"
    assert not result.ok  # nothing was found, so it never counts as an answer
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_web_search_needs_a_query(registry: SkillRegistry) -> None:
    assert registry.execute("web_search", {"query": " "}).output == "Error: What should I search the web for?"
    assert not registry.execute("web_search", {}).ok


def test_web_search_is_described_for_the_model(registry: SkillRegistry) -> None:
    skill = registry.get("web_search")
    assert skill is not None
    assert "say which website the answer came from" in skill.description
    assert "use search_in_browser instead" in skill.description
    assert not skill.action  # it only reads: it never changes anything


# -- run_search, with a fake ddgs package ----------------------------------------------------


class DDGSException(Exception):
    pass


class RatelimitException(DDGSException):
    pass


def fake_ddgs(monkeypatch: pytest.MonkeyPatch, behaviour: Any) -> list[dict[str, Any]]:
    """Install a fake ``ddgs`` package whose DDGS().text() does ``behaviour``."""
    calls: list[dict[str, Any]] = []

    class DDGS:
        def __init__(self, timeout: int | None = 5) -> None:
            calls.append({"timeout": timeout})

        def text(self, query: str, **options: Any) -> list[dict[str, str]]:
            calls.append({"query": query, **options})
            if isinstance(behaviour, BaseException):
                raise behaviour
            return list(behaviour)

    package = types.ModuleType("ddgs")
    package.DDGS = DDGS  # type: ignore[attr-defined]
    exceptions = types.ModuleType("ddgs.exceptions")
    exceptions.DDGSException = DDGSException  # type: ignore[attr-defined]
    exceptions.RatelimitException = RatelimitException  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ddgs", package)
    monkeypatch.setitem(sys.modules, "ddgs.exceptions", exceptions)
    return calls


@pytest.fixture
def real_run_search() -> Any:
    """The real run_search, to be used with a fake ddgs package."""
    return REAL_RUN_SEARCH


def test_run_search_uses_ddgs(monkeypatch: pytest.MonkeyPatch, real_run_search: Any) -> None:
    calls = fake_ddgs(monkeypatch, RESULTS[:1])
    assert real_run_search("python news", 3) == RESULTS[:1]
    assert calls == [{"timeout": module.TIMEOUT_SECONDS}, {"query": "python news", "max_results": 3}]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RatelimitException("202 Ratelimit"), module.BUSY),
        (DDGSException("error sending request: dns error"), module.NO_INTERNET),
        (OSError("Network is unreachable"), module.NO_INTERNET),
    ],
)
def test_run_search_problems_are_plain_sentences(
    monkeypatch: pytest.MonkeyPatch, real_run_search: Any, error: Exception, expected: str
) -> None:
    fake_ddgs(monkeypatch, error)
    with pytest.raises(module.SearchUnavailable) as info:
        real_run_search("python news")
    assert str(info.value) == expected


def test_run_search_no_results_is_an_empty_list(monkeypatch: pytest.MonkeyPatch, real_run_search: Any) -> None:
    fake_ddgs(monkeypatch, DDGSException("No results found."))
    assert real_run_search("zzqqxx") == []


def test_run_search_without_the_package_says_how_to_install_it(
    monkeypatch: pytest.MonkeyPatch, real_run_search: Any
) -> None:
    monkeypatch.setitem(sys.modules, "ddgs", None)  # "import ddgs" fails
    with pytest.raises(module.SearchUnavailable) as info:
        real_run_search("python news")
    assert str(info.value).startswith("Web search needs the ddgs package. In the NEON folder, run: ")
    assert 'pip install -e ".[voice]"' in str(info.value)
