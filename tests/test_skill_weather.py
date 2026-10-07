"""The weather skill with a fake Open-Meteo (the tests never use the internet)."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from neon.config import Settings
from neon.skills import SkillRegistry
from neon.skills import weather as module

#: The real function (conftest.py replaces it in every test, so that no test uses the internet).
REAL_FETCH_JSON = module.fetch_json

MUMBAI = {"name": "Mumbai", "latitude": 19.07, "longitude": 72.88, "country": "India", "admin1": "Maharashtra"}
PUNE_US = {"name": "Pune", "latitude": 40.0, "longitude": -80.0, "country": "United States", "country_code": "US"}
PUNE_IN = {"name": "Pune", "latitude": 18.52, "longitude": 73.86, "country": "India", "country_code": "IN",
           "admin1": "Maharashtra"}  # fmt: skip
FORECAST = {
    "current": {
        "temperature_2m": 29.4,
        "apparent_temperature": 33.2,
        "relative_humidity_2m": 78,
        "weather_code": 2,
        "wind_speed_10m": 12.3,
    },
    "daily": {
        "weather_code": [61, 0],
        "temperature_2m_max": [31.2, 30.6],
        "temperature_2m_min": [25.8, 24.9],
        "precipitation_probability_max": [70, 10],
    },
}


class FakeOpenMeteo:
    """Answers geocoding and forecast requests, and records them."""

    def __init__(self, places: list[dict[str, Any]], forecast: Any = FORECAST) -> None:
        self.places = places
        self.forecast = forecast
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float = 10.0) -> Any:
        self.urls.append(url)
        if url.startswith(module.GEOCODING_URL):
            return {"results": self.places} if self.places else {"generationtime_ms": 0.5}
        assert url.startswith(module.FORECAST_URL)
        if isinstance(self.forecast, BaseException):
            raise self.forecast
        return self.forecast

    def query(self, index: int) -> dict[str, list[str]]:
        return parse_qs(urlsplit(self.urls[index]).query)


@pytest.fixture
def open_meteo(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    fake = FakeOpenMeteo([MUMBAI])
    monkeypatch.setattr(module, "fetch_json", fake)
    return fake


def test_weather_now_and_today(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    result = registry.execute("get_weather", {"place": "Mumbai"})
    assert result.ok
    assert result.output == (
        "Right now in Mumbai, Maharashtra, India it's 29°C (feels like 33°C) and partly cloudy, wind 12 km/h, "
        "humidity 78%. Today: light rain, 26 to 31°C, 70% chance of rain. (From Open-Meteo.)"
    )
    assert open_meteo.query(0) == {"name": ["Mumbai"], "count": ["5"], "language": ["en"], "format": ["json"]}
    forecast = open_meteo.query(1)
    assert (forecast["latitude"], forecast["longitude"], forecast["timezone"]) == (["19.07"], ["72.88"], ["auto"])
    assert not registry.get("get_weather").action  # type: ignore[union-attr]


def test_weather_tomorrow(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    result = registry.execute("get_weather", {"place": "the city of Mumbai", "day": "tomorrow"})
    assert result.output == (
        "Tomorrow in Mumbai, Maharashtra, India: clear sky, 25 to 31°C, 10% chance of rain. (From Open-Meteo.)"
    )
    assert open_meteo.query(0)["name"] == ["Mumbai"]


def test_a_country_after_a_comma_picks_the_right_place(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    open_meteo.places = [PUNE_US, PUNE_IN]
    result = registry.execute("get_weather", {"place": "Pune, India"})
    assert result.output.startswith("Right now in Pune, Maharashtra, India")
    assert open_meteo.query(0)["name"] == ["Pune"]
    assert open_meteo.query(1)["latitude"] == ["18.52"]


def test_no_place_uses_the_home_city(data_dir: Any, open_meteo: FakeOpenMeteo) -> None:
    from neon.skills.registry import SkillContext, discover_skills

    registry = discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir, settings=Settings(city="Mumbai"))))
    assert registry.execute("get_weather", {"place": "here"}).output.startswith("Right now in Mumbai")
    assert open_meteo.query(0)["name"] == ["Mumbai"]


def test_no_place_and_no_home_city_asks_which(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    result = registry.execute("get_weather", {})
    assert result.ok
    assert result.output == module.ASK_CITY
    assert "NEON_CITY=Mumbai" in result.output
    assert open_meteo.urls == []


def test_unknown_place(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    open_meteo.places = []
    result = registry.execute("get_weather", {"place": "Atlantis"})
    assert result.output == (
        "Error: I couldn't find a place called \"Atlantis\". "
        "Try the name of a city or town, for example: weather in Pune."
    )


def test_no_internet(registry: SkillRegistry) -> None:
    result = registry.execute("get_weather", {"place": "Mumbai"})  # conftest: the internet is "down"
    assert not result.ok
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_an_odd_answer_from_the_service(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    open_meteo.forecast = {"current": {}, "daily": {}}
    result = registry.execute("get_weather", {"place": "Mumbai"})
    assert result.output == "Error: The weather service sent an answer I couldn't read. Please try again later."


def test_missing_details_are_left_out(registry: SkillRegistry, open_meteo: FakeOpenMeteo) -> None:
    open_meteo.forecast = {
        "current": {"temperature_2m": 20.0, "weather_code": 999},
        "daily": {"weather_code": [3], "temperature_2m_max": [22], "temperature_2m_min": [15]},
    }
    assert registry.execute("get_weather", {"place": "Mumbai"}).output == (
        "Right now in Mumbai, Maharashtra, India it's 20°C and unknown conditions. Today: cloudy, 15 to 22°C. "
        "(From Open-Meteo.)"
    )


@pytest.mark.parametrize(
    ("said", "place"),
    [("Mumbai", "Mumbai"), (" in Pune. ", "Pune"), ("Pune city", "Pune"), ("the town of Ooty", "Ooty"),
     ("here", ""), ("my city", ""), ("Today", ""), ("New York City", "New York")],
)  # fmt: skip
def test_clean_place(said: str, place: str) -> None:
    assert module.clean_place(said) == place


# -- fetch_json, with a fake urlopen ------------------------------------------------------------


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_fetch_json_reads_json(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[Any] = []

    def urlopen(request: Any, timeout: float) -> FakeResponse:
        requests.append((request, timeout))
        return FakeResponse(json.dumps({"ok": True}).encode("utf-8"))

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    assert REAL_FETCH_JSON("https://api.open-meteo.com/v1/forecast?x=1", 3) == {"ok": True}
    request, timeout = requests[0]
    assert timeout == 3
    assert request.get_header("User-agent").startswith("NEON-assistant")


@pytest.mark.parametrize(
    "problem",
    [urllib.error.URLError("getaddrinfo failed"), TimeoutError("timed out"), ConnectionResetError("reset")],
)
def test_fetch_json_turns_network_problems_into_one_error(monkeypatch: pytest.MonkeyPatch, problem: Exception) -> None:
    def urlopen(request: Any, timeout: float) -> FakeResponse:
        raise problem

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    with pytest.raises(module.WeatherUnavailable):
        REAL_FETCH_JSON("https://api.open-meteo.com/v1/forecast")


def test_fetch_json_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda request, timeout: FakeResponse(b"<html>"))
    with pytest.raises(module.WeatherUnavailable):
        REAL_FETCH_JSON("https://api.open-meteo.com/v1/forecast")
