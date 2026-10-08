"""The small web helper the answer skills share, with a fake urlopen (no internet)."""

from __future__ import annotations

import json
import urllib.error
from typing import Any

import pytest

from neon.skills import _http as module
from tests.test_skill_weather import FakeResponse

#: The real function (conftest.py replaces it in every test, so that no test uses the internet).
REAL_GET_JSON = module.get_json


def test_reads_json_with_a_user_agent_and_a_short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[Any] = []

    def urlopen(request: Any, timeout: float) -> FakeResponse:
        requests.append((request, timeout))
        return FakeResponse(json.dumps({"ok": True}).encode("utf-8"))

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    assert REAL_GET_JSON("https://example.org/x") == {"ok": True}
    request, timeout = requests[0]
    assert timeout == module.TIMEOUT_SECONDS
    assert request.get_header("User-agent").startswith("NEON-assistant")


def test_404_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(request: Any, timeout: float) -> FakeResponse:
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    with pytest.raises(module.NotFound):
        REAL_GET_JSON("https://example.org/missing")


@pytest.mark.parametrize(
    "problem",
    [urllib.error.URLError("getaddrinfo failed"), TimeoutError("timed out"), ConnectionResetError("reset"),
     urllib.error.HTTPError("https://example.org", 503, "Busy", None, None)],  # type: ignore[arg-type]
)  # fmt: skip
def test_network_problems_are_unavailable(monkeypatch: pytest.MonkeyPatch, problem: Exception) -> None:
    def urlopen(request: Any, timeout: float) -> FakeResponse:
        raise problem

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    with pytest.raises(module.Unavailable):
        REAL_GET_JSON("https://example.org/x")


def test_not_json_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda request, timeout: FakeResponse(b"<html>"))
    with pytest.raises(module.Unavailable):
        REAL_GET_JSON("https://example.org/x")
