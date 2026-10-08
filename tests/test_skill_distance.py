"""The distance skill with a fake Open-Meteo and a fake OSRM (the tests never use the internet)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from neon.config import Settings
from neon.skills import SkillRegistry, _http, weather
from neon.skills import distance as module
from neon.skills.registry import SkillContext, discover_skills

MUMBAI = {"name": "Mumbai", "latitude": 19.07283, "longitude": 72.88261, "country": "India", "admin1": "Maharashtra",
          "population": 12691836}  # fmt: skip
PUNE_US = {"name": "Pune", "latitude": 40.0, "longitude": -80.0, "country": "United States", "admin1": "Ohio",
           "population": 120}  # fmt: skip
PUNE = {"name": "Pune", "latitude": 18.51957, "longitude": 73.85535, "country": "India", "admin1": "Maharashtra",
        "population": 3124458}  # fmt: skip
PARIS_TX = {"name": "Paris", "latitude": 33.66, "longitude": -95.56, "country": "United States", "admin1": "Texas",
            "population": 24171}  # fmt: skip
PARIS = {"name": "Paris", "latitude": 48.85341, "longitude": 2.3488, "country": "France", "admin1": "Île-de-France",
         "population": 2138551}  # fmt: skip
LONDON = {"name": "London", "latitude": 51.50853, "longitude": -0.12574, "country": "United Kingdom",
          "admin1": "England", "population": 8961989}  # fmt: skip
ROUTE = {"code": "Ok", "routes": [{"distance": 148230.5, "duration": 11130.2}]}


class FakeMaps:
    """Answers geocoding (by place name) and OSRM route requests, and records them."""

    def __init__(self, places: dict[str, list[dict[str, Any]]], route: Any = ROUTE) -> None:
        self.places = places
        self.route = route
        self.geocoding: list[dict[str, list[str]]] = []
        self.routes: list[tuple[str, float]] = []

    def geocode(self, url: str, timeout: float = 10.0) -> Any:
        assert url.startswith(weather.GEOCODING_URL)
        query = parse_qs(urlsplit(url).query)
        self.geocoding.append(query)
        found = self.places.get(query["name"][0].lower(), [])
        return {"results": found} if found else {"generationtime_ms": 0.4}

    def osrm(self, url: str, timeout: float = 8.0) -> Any:
        assert url.startswith(module.OSRM_URL)
        self.routes.append((url, timeout))
        if isinstance(self.route, BaseException):
            raise self.route
        return self.route


@pytest.fixture
def maps(monkeypatch: pytest.MonkeyPatch) -> FakeMaps:
    fake = FakeMaps({"mumbai": [MUMBAI], "pune": [PUNE_US, PUNE], "paris": [PARIS_TX, PARIS], "london": [LONDON]})
    monkeypatch.setattr(weather, "fetch_json", fake.geocode)
    monkeypatch.setattr(_http, "get_json", fake.osrm)
    return fake


def test_straight_line_and_road(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune"})
    assert result.ok
    assert result.output == (
        "From Mumbai (Maharashtra, India) to Pune (Maharashtra, India) it's about 119 km in a straight line. "
        "By road it's about 148 km, roughly 3 hours 6 minutes of driving without traffic or stops. "
        "(Places from Open-Meteo, road route from OpenStreetMap via OSRM.)"
    )
    url, timeout = maps.routes[0]
    assert url == f"{module.OSRM_URL}/72.882610,19.072830;73.855350,18.519570?overview=false"
    assert timeout == module.ROAD_TIMEOUT_SECONDS
    assert maps.geocoding[0]["count"] == ["10"]
    assert not registry.get("get_distance").action  # type: ignore[union-attr]


def test_miles(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune", "unit": "miles"})
    assert "about 74 miles (119 km) in a straight line" in result.output
    assert "By road it's about 92 miles (148 km)" in result.output


def test_the_most_populous_match_is_used_and_named(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Paris", "destination": "London"})
    assert result.output.startswith("From Paris (Île-de-France, France) to London (England, United Kingdom) it's about")
    assert "344 km in a straight line" in result.output


def test_a_country_after_a_comma_wins(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Paris, Texas", "destination": "London"})
    assert result.output.startswith("From Paris (Texas, United States) to London")


def test_no_road_route_gives_the_straight_line(registry: SkillRegistry, maps: FakeMaps) -> None:
    maps.route = _http.Unavailable("timed out")
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune"})
    assert result.ok
    assert result.output == (
        "From Mumbai (Maharashtra, India) to Pune (Maharashtra, India) it's about 119 km in a straight line. "
        "I couldn't get a road route for this trip just now, so that's the straight-line distance. "
        "(Places from Open-Meteo.)"
    )


@pytest.mark.parametrize(
    "route",
    [{"code": "NoRoute", "message": "Impossible route"}, {"code": "Ok", "routes": []}, {"code": "Ok"},
     {"code": "Ok", "routes": [{"distance": "x"}]}, ["odd"], _http.NotFound("404")],
)  # fmt: skip
def test_odd_road_answers_give_the_straight_line(registry: SkillRegistry, maps: FakeMaps, route: Any) -> None:
    maps.route = route
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune"})
    assert result.ok
    assert "I couldn't get a road route" in result.output


def test_here_means_the_home_city(data_dir: Path, maps: FakeMaps) -> None:
    registry = discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir, settings=Settings(city="Mumbai"))))
    result = registry.execute("get_distance", {"origin": "here", "destination": "Pune"})
    assert result.output.startswith("From Mumbai (Maharashtra, India) to Pune")


def test_here_without_a_home_city_asks(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "here", "destination": "Pune"})
    assert not result.ok
    assert result.output == f"Error: {module.ASK_HOME}"
    assert maps.geocoding == []


def test_the_same_place(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "mumbai"})
    assert result.output == "Mumbai (Maharashtra, India) and Mumbai (Maharashtra, India) are the same place, as far as I can tell."
    assert maps.routes == []


def test_unknown_place(registry: SkillRegistry, maps: FakeMaps) -> None:
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Atlantis"})
    assert result.output == (
        "Error: I couldn't find a place called \"Atlantis\". "
        "Try the name of a city or town, for example: distance between Mumbai and Pune."
    )


@pytest.mark.parametrize("place", ["the Moon", "moon", "Mars", "the sun"])
def test_not_a_place_on_earth(registry: SkillRegistry, maps: FakeMaps, place: str) -> None:
    result = registry.execute("get_distance", {"origin": "Earth", "destination": place})
    assert result.output == f"Error: {module.NOT_ON_EARTH}"
    assert maps.geocoding == []


def test_no_internet(registry: SkillRegistry) -> None:
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune"})  # conftest: offline
    assert not result.ok
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_an_odd_geocoding_answer(registry: SkillRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(weather, "fetch_json", lambda url, timeout=10.0: {"results": [{"latitude": "x", "longitude": 1}]})
    result = registry.execute("get_distance", {"origin": "Mumbai", "destination": "Pune"})
    assert result.output == "Error: The map service sent an answer I couldn't read. Please try again later."


@pytest.mark.parametrize(
    ("points", "km"),
    [((19.07283, 72.88261, 18.51957, 73.85535), 119.0), ((48.85341, 2.3488, 51.50853, -0.12574), 343.9),
     ((0.0, 0.0, 0.0, 180.0), 20015.1), ((10.0, 10.0, 10.0, 10.0), 0.0)],
)  # fmt: skip
def test_haversine(points: tuple[float, float, float, float], km: float) -> None:
    assert module.haversine_km(*points) == pytest.approx(km, abs=0.5)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(30, "1 minute"), (2700, "45 minutes"), (3600, "1 hour"), (11130, "3 hours 6 minutes"),
     (7260, "2 hours 1 minute"), (40000, "11 hours"), (200000, "56 hours")],
)  # fmt: skip
def test_format_duration(seconds: float, text: str) -> None:
    assert module.format_duration(seconds) == text


@pytest.mark.parametrize(
    ("km", "miles", "text"),
    [(4.25, False, "4.2 km"), (4.0, False, "4 km"), (148.2, False, "148 km"), (1234.5, False, "1,234 km"),
     (148.2, True, "92 miles (148 km)"), (3.0, True, "1.9 miles (3 km)")],
)  # fmt: skip
def test_format_distance(km: float, miles: bool, text: str) -> None:
    assert module.format_distance(km, miles=miles) == text
