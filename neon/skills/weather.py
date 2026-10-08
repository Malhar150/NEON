"""Skill: the weather now, today and tomorrow, from Open-Meteo (free, no account or key).

The place is looked up with Open-Meteo's geocoding service, then its forecast
service gives the current conditions and the next two days. Without a place,
``NEON_CITY`` from ``.env`` is used; if that is empty too, Neon asks which city.
It needs the internet; without it, it says so plainly.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from neon.skills.registry import SkillContext, SkillError, skill

log = logging.getLogger(__name__)

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 10.0
USER_AGENT = "NEON-assistant (https://github.com/Malhar150/NEON)"

NO_INTERNET = (
    "I couldn't get the weather because I couldn't reach the weather service. "
    "Check that the computer is connected to the internet, then try again."
)
ASK_CITY = (
    "Which city should I check? Say, for example: weather in Mumbai. "
    "To skip this question next time, put your city in .env, for example: NEON_CITY=Mumbai"
)

# WMO weather codes, in plain words.
_CONDITIONS = {
    0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy",
    45: "foggy", 48: "foggy with frost",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "heavy freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with heavy hail",
}  # fmt: skip


class WeatherUnavailable(Exception):
    """The weather service could not be reached or sent something unexpected."""


def fetch_json(url: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    """GET ``url`` and decode its JSON. Raises :class:`WeatherUnavailable`. Tests replace this function."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise WeatherUnavailable(str(exc)) from exc


@skill(
    name="get_weather",
    description=(
        "Get the weather for a city from the internet: the current conditions and today's or "
        "tomorrow's forecast (temperature, rain chance, wind). Leave 'place' empty for the user's home city."
    ),
    parameters={
        "type": "object",
        "properties": {
            "place": {"type": "string", "description": "The city or town, e.g. 'Mumbai' or 'Pune, India'."},
            "day": {"type": "string", "enum": ["today", "tomorrow"], "description": "Which day (default today)."},
        },
    },
)
def get_weather(context: SkillContext, place: str = "", day: str = "today") -> str:
    place = clean_place(place)
    if not place:
        place = clean_place(str(getattr(context.settings, "city", "") or ""))
    if not place:
        return ASK_CITY
    try:
        found = find_place(place)
        if found is None:
            raise SkillError(
                f'I couldn\'t find a place called "{place}". '
                "Try the name of a city or town, for example: weather in Pune."
            )
        forecast = fetch_json(_forecast_url(found["latitude"], found["longitude"]))
        return describe_weather(place_name(found), forecast, day)
    except WeatherUnavailable as exc:
        log.warning("The weather service could not be reached: %s", exc, exc_info=True)
        raise SkillError(NO_INTERNET) from None
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        log.warning("The weather service sent something unexpected: %r", exc, exc_info=True)
        raise SkillError("The weather service sent an answer I couldn't read. Please try again later.") from None


def clean_place(place: str) -> str:
    """ "the city of Pune" -> "Pune"; "here" and "my city" mean the home city (empty)."""
    text = " ".join(place.replace("’", "'").split()).strip(" .,!?")
    text = re.sub(r"^(?:in|at|for)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:the\s+)?(?:city|town)\s+of\s+", "", text, flags=re.IGNORECASE)
    if re.fullmatch(r"(?:here|home|outside|today|tomorrow|my\s+(?:city|town|area|place))?", text, re.IGNORECASE):
        return ""
    text = re.sub(r"\s+(?:city|town)$", "", text, flags=re.IGNORECASE) if len(text.split()) > 1 else text
    return text[:100]


def find_place(place: str, *, populous: bool = False) -> dict[str, Any] | None:
    """The best match for ``place`` from Open-Meteo's geocoding, or None when there is none.

    "Pune, India" is looked up as "Pune", and a result in India is preferred.
    With ``populous=True`` (used for distances) the match with the most people
    wins, so "Paris" is the one in France rather than a small town of that name.
    """
    name, _, hint = place.partition(",")
    name, hint = name.strip(), hint.strip().lower()
    count = 10 if populous else 5
    query = urllib.parse.urlencode({"name": name, "count": count, "language": "en", "format": "json"})
    data = fetch_json(f"{GEOCODING_URL}?{query}")
    results = [item for item in (data.get("results") or []) if isinstance(item, dict)]
    results = [item for item in results if "latitude" in item and "longitude" in item]
    if hint:
        matching = [
            item
            for item in results
            if hint in f"{item.get('country', '')} {item.get('country_code', '')} {item.get('admin1', '')}".lower()
        ]
        results = matching or results
    if not results:
        return None
    if populous:
        return max(results, key=_population)  # the first of equals wins, so Open-Meteo's order breaks ties
    return results[0]


def _population(item: dict[str, Any]) -> float:
    value = item.get("population")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _forecast_url(latitude: Any, longitude: Any) -> str:
    query = urllib.parse.urlencode(
        {
            "latitude": float(latitude),
            "longitude": float(longitude),
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 2,
        }
    )
    return f"{FORECAST_URL}?{query}"


def place_name(found: dict[str, Any]) -> str:
    """ "Pune, Maharashtra, India": the name, then the region and the country when they differ."""
    parts = [str(found.get("name") or "").strip()]
    for key in ("admin1", "country"):
        value = str(found.get(key) or "").strip()
        if value and value not in parts:
            parts.append(value)
    return ", ".join(part for part in parts if part)


def describe_weather(place: str, forecast: dict[str, Any], day: str = "today") -> str:
    """The forecast in one or two plain sentences."""
    daily = forecast["daily"]
    index = 1 if day == "tomorrow" else 0
    high = round(float(daily["temperature_2m_max"][index]))
    low = round(float(daily["temperature_2m_min"][index]))
    sky = _condition(daily["weather_code"][index])
    rain = _rain_chance(daily.get("precipitation_probability_max"), index)
    if day == "tomorrow":
        return f"Tomorrow in {place}: {sky}, {low} to {high}°C{rain}. (From Open-Meteo.)"
    current = forecast["current"]
    temperature = round(float(current["temperature_2m"]))
    feels = current.get("apparent_temperature")
    feels_text = ""
    if isinstance(feels, (int, float)) and abs(round(feels) - temperature) >= 2:
        feels_text = f" (feels like {round(feels)}°C)"
    wind = current.get("wind_speed_10m")
    wind_text = f", wind {round(wind)} km/h" if isinstance(wind, (int, float)) else ""
    humidity = current.get("relative_humidity_2m")
    humidity_text = f", humidity {round(humidity)}%" if isinstance(humidity, (int, float)) else ""
    return (
        f"Right now in {place} it's {temperature}°C{feels_text} and {_condition(current.get('weather_code'))}"
        f"{wind_text}{humidity_text}. Today: {sky}, {low} to {high}°C{rain}. (From Open-Meteo.)"
    )


def _condition(code: Any) -> str:
    if isinstance(code, (int, float)) and int(code) in _CONDITIONS:
        return _CONDITIONS[int(code)]
    return "unknown conditions"


def _rain_chance(values: Any, index: int) -> str:
    try:
        chance = values[index]
    except (TypeError, IndexError, KeyError):
        return ""
    if not isinstance(chance, (int, float)):
        return ""
    return f", {round(chance)}% chance of rain"
