"""Skill: the distance and driving time between two places (free services, no account or key).

Both places are looked up with Open-Meteo's geocoding (the same service as the
weather). When a name fits several places, the one with the most people is
used, and the reply names its region and country so the user can see which
one it was. The straight-line distance is worked out on the computer; the road
distance and driving time come from the free public OSRM route server
(OpenStreetMap data). If that server doesn't answer, Neon gives the
straight-line distance and says so. Without the internet, it says so plainly.
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from neon.skills import _http, weather
from neon.skills.registry import SkillContext, SkillError, skill

log = logging.getLogger(__name__)

OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
ROAD_TIMEOUT_SECONDS = 6.0
EARTH_RADIUS_KM = 6371.0088
KM_PER_MILE = 1.609344

NO_INTERNET = (
    "I couldn't work out the distance because I couldn't reach the map service. "
    "Check that the computer is connected to the internet, then try again."
)
ASK_HOME = (
    'Which place do you mean by "here"? Name it, for example: distance between Mumbai and Pune. '
    "To skip this question next time, put your city in .env, for example: NEON_CITY=Mumbai"
)
NOT_ON_EARTH = (
    "I can only measure distances between places on Earth, such as cities and towns. "
    "For that question I'd need to search the web."
)
#: Things that are not places on a map: "how far is the moon from earth" goes to the model instead.
NOT_PLACES = frozenset(
    {"moon", "the moon", "sun", "the sun", "earth", "the earth", "mars", "venus", "mercury", "jupiter", "saturn",
     "uranus", "neptune", "pluto", "space", "the sky", "sky", "the stars", "stars", "a star", "galaxy",
     "the galaxy", "the milky way", "milky way", "andromeda", "the iss", "iss", "international space station",
     "heaven", "hell", "the horizon", "horizon"}
)  # fmt: skip


@skill(
    name="get_distance",
    description=(
        "Get the real distance between two places (cities, towns, landmarks): the straight-line "
        "distance, and the road distance and driving time when there is a road route. Use it for "
        "any 'how far' or 'distance between' question instead of guessing."
    ),
    parameters={
        "type": "object",
        "properties": {
            "origin": {"type": "string", "description": "Where the trip starts, e.g. 'Mumbai' or 'Paris, France'."},
            "destination": {"type": "string", "description": "Where it ends, e.g. 'Pune'."},
            "unit": {
                "type": "string",
                "enum": ["km", "miles"],
                "description": "Kilometres (default) or miles, if the user asked for miles.",
            },
        },
        "required": ["origin", "destination"],
    },
)
def get_distance(context: SkillContext, origin: str, destination: str, unit: str = "km") -> str:
    home = weather.clean_place(str(getattr(context.settings, "city", "") or ""))
    start = _place(origin, home)
    end = _place(destination, home)
    try:
        first = _find(start)
        second = _find(end)
        lat1, lon1 = float(first["latitude"]), float(first["longitude"])
        lat2, lon2 = float(second["latitude"]), float(second["longitude"])
    except weather.WeatherUnavailable as exc:
        log.warning("The map service could not be reached: %s", exc, exc_info=True)
        raise SkillError(NO_INTERNET) from None
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        log.warning("The map service sent something unexpected: %r", exc, exc_info=True)
        raise SkillError("The map service sent an answer I couldn't read. Please try again later.") from None
    names = f"{_describe(first)} to {_describe(second)}"
    straight = haversine_km(lat1, lon1, lat2, lon2)
    if straight < 0.5:
        return f"{_describe(first)} and {_describe(second)} are the same place, as far as I can tell."
    miles = unit == "miles"
    reply = f"From {names} it's about {format_distance(straight, miles=miles)} in a straight line."
    road = road_route(lat1, lon1, lat2, lon2)
    if road is None:
        reply += " I couldn't get a road route for this trip just now, so that's the straight-line distance."
        return reply + " (Places from Open-Meteo.)"
    meters, seconds = road
    reply += (
        f" By road it's about {format_distance(meters / 1000, miles=miles)}, "
        f"roughly {format_duration(seconds)} of driving without traffic or stops."
    )
    return reply + " (Places from Open-Meteo, road route from OpenStreetMap via OSRM.)"


def _place(said: str, home: str) -> str:
    """The place to look up: "here" and "my city" mean the home city from .env."""
    raw = " ".join(said.replace("’", "'").split()).strip(" .,!?")
    if raw.lower() in NOT_PLACES:
        raise SkillError(NOT_ON_EARTH)
    place = weather.clean_place(said)
    if place.lower() in NOT_PLACES:
        raise SkillError(NOT_ON_EARTH)
    if place:
        return place
    if home:
        return home
    if raw:
        raise SkillError(ASK_HOME)
    raise SkillError("Which two places should I measure between? For example: distance between Mumbai and Pune.")


def _find(place: str) -> dict[str, Any]:
    found = weather.find_place(place, populous=True)
    if found is None:
        raise SkillError(
            f'I couldn\'t find a place called "{place}". '
            "Try the name of a city or town, for example: distance between Mumbai and Pune."
        )
    return found


def _describe(found: dict[str, Any]) -> str:
    """ "Pune (Maharashtra, India)": the name with its region and country, so the user sees which one."""
    full = weather.place_name(found)
    name, _, rest = full.partition(", ")
    return f"{name} ({rest})" if rest else name


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """The great-circle ("as the crow flies") distance in kilometres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def road_route(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float] | None:
    """(metres, seconds) by car from OSRM, or None when there is no route or the server didn't answer."""
    url = f"{OSRM_URL}/{lon1:.6f},{lat1:.6f};{lon2:.6f},{lat2:.6f}?overview=false"
    try:
        data = _http.get_json(url, timeout=ROAD_TIMEOUT_SECONDS)
        if data.get("code") != "Ok":
            return None
        route = data["routes"][0]
        meters, seconds = float(route["distance"]), float(route["duration"])
    except (_http.Unavailable, _http.NotFound) as exc:
        log.info("No road route from OSRM: %s", exc)
        return None
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        log.info("OSRM sent something unexpected: %r", exc)
        return None
    if not (math.isfinite(meters) and math.isfinite(seconds)) or meters <= 0 or seconds <= 0:
        return None
    return meters, seconds


def format_distance(km: float, *, miles: bool = False) -> str:
    """ "148 km", "4.2 km", "1,234 km", or "92 miles (148 km)"."""
    if miles:
        return f"{_number(km / KM_PER_MILE)} miles ({_number(km)} km)"
    return f"{_number(km)} km"


def _number(value: float) -> str:
    if value < 10:
        text = f"{value:.1f}"
        return re.sub(r"\.0$", "", text)
    return f"{round(value):,}"


def format_duration(seconds: float) -> str:
    """ "45 minutes", "3 hours 5 minutes", "1 hour"."""
    minutes = max(1, round(seconds / 60))
    if minutes >= 600:  # 10 hours or more: the minutes don't matter
        minutes = round(minutes / 60) * 60
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return " ".join(parts)
