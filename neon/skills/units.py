"""Skill: convert units, fully offline (no internet needed).

Length, weight, temperature, volume, speed, area, time and data size. Every
unit is stored as how many of its kind's base unit it is (metres, kilograms,
litres, metres per second, square metres, seconds, bytes); temperatures have
their own formulas. :func:`find_unit` understands names, plurals and short
forms ("km", "kilometres", "miles", "°F", "fl oz"), and the router uses it to
spot commands such as "convert 5 km to miles" (see :mod:`neon.core.router`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from neon.skills.registry import SkillError, skill


@dataclass(frozen=True)
class Unit:
    """A unit: its kind ("length"), its plain name ("kilometre") and its size in the kind's base unit."""

    kind: str
    name: str
    plural: str
    factor: float = 1.0


def _unit(kind: str, name: str, factor: float, *aliases: str, plural: str = "") -> tuple[Unit, tuple[str, ...]]:
    return Unit(kind, name, plural or f"{name}s", factor), aliases


_INCH = 0.0254
_FOOT = 0.3048
_YARD = 0.9144
_MILE = 1609.344
_POUND = 0.45359237
_US_GALLON = 3.785411784
_UK_GALLON = 4.54609
_US_FLUID_OUNCE = _US_GALLON / 128
_DAY = 86400.0
_YEAR = 365.2425 * _DAY

_UNITS = [
    # length (metres)
    _unit("length", "kilometre", 1000.0, "km", "kms", "kilometer", "kilometers", "kilometres", "kilo metre"),
    _unit("length", "metre", 1.0, "m", "meter", "meters", "metres", "mtr", "mtrs"),
    _unit("length", "centimetre", 0.01, "cm", "cms", "centimeter", "centimeters", "centimetres"),
    _unit("length", "millimetre", 0.001, "mm", "millimeter", "millimeters", "millimetres"),
    _unit("length", "micrometre", 1e-6, "µm", "um", "micron", "microns", "micrometer", "micrometers"),
    _unit("length", "nanometre", 1e-9, "nm", "nanometer", "nanometers", "nanometres"),
    _unit("length", "mile", _MILE, "mi", "miles"),
    _unit("length", "yard", _YARD, "yd", "yds", "yards"),
    _unit("length", "foot", _FOOT, "ft", "feet", "foot", "'", plural="feet"),
    _unit("length", "inch", _INCH, "in", "inches", '"', plural="inches"),
    _unit("length", "nautical mile", 1852.0, "nmi", "nautical miles"),
    _unit("length", "light year", 9.4607304725808e15, "light-year", "light years", "light-years", "ly"),
    # weight (kilograms)
    _unit("weight", "tonne", 1000.0, "t", "tonnes", "metric ton", "metric tons", "ton", "tons", "metric tonne"),
    _unit("weight", "kilogram", 1.0, "kg", "kgs", "kilo", "kilos", "kilograms", "kilogramme", "kilogrammes"),
    _unit("weight", "gram", 0.001, "g", "gm", "gms", "gr", "grams", "gramme", "grammes"),
    _unit("weight", "milligram", 1e-6, "mg", "milligrams"),
    _unit("weight", "microgram", 1e-9, "µg", "mcg", "ug", "micrograms"),
    _unit("weight", "pound", _POUND, "lb", "lbs", "pounds"),
    _unit("weight", "ounce", _POUND / 16, "oz", "ounces"),
    _unit("weight", "stone", 6.35029318, "st", "stones", plural="stone"),
    _unit("weight", "US ton", 907.18474, "short ton", "short tons", "us ton", "us tons"),
    _unit("weight", "long ton", 1016.0469088, "long tons", "imperial ton", "imperial tons", "uk ton", "uk tons"),
    _unit("weight", "carat", 0.0002, "ct", "carats"),
    # temperature (special formulas)
    _unit("temperature", "degree Celsius", 1.0, "c", "°c", "celsius", "centigrade", "degree c", "degrees c",
          "degree celsius", "degrees celsius", "deg c", plural="degrees Celsius"),
    _unit("temperature", "degree Fahrenheit", 1.0, "f", "°f", "fahrenheit", "farenheit", "degree f", "degrees f",
          "degree fahrenheit", "degrees fahrenheit", "deg f", plural="degrees Fahrenheit"),
    _unit("temperature", "kelvin", 1.0, "k", "kelvins", "degree kelvin", "degrees kelvin", plural="kelvin"),
    # volume (litres)
    _unit("volume", "litre", 1.0, "l", "ltr", "ltrs", "liter", "liters", "litres", "lt"),
    _unit("volume", "millilitre", 0.001, "ml", "milliliter", "milliliters", "millilitres", "cc", "cubic centimetre",
          "cubic centimeter", "cubic centimetres", "cubic centimeters", "cm3", "cm³"),
    _unit("volume", "centilitre", 0.01, "cl", "centiliter", "centiliters", "centilitres"),
    _unit("volume", "decilitre", 0.1, "dl", "deciliter", "deciliters", "decilitres"),
    _unit("volume", "cubic metre", 1000.0, "m3", "m³", "cubic meter", "cubic meters", "cubic metres"),
    _unit("volume", "cubic foot", 28.316846592, "ft3", "ft³", "cubic feet", "cu ft", plural="cubic feet"),
    _unit("volume", "cubic inch", 0.016387064, "in3", "in³", "cubic inches", "cu in", plural="cubic inches"),
    _unit("volume", "US gallon", _US_GALLON, "gallon", "gallons", "gal", "us gallon", "us gallons"),
    _unit("volume", "UK gallon", _UK_GALLON, "uk gallon", "uk gallons", "imperial gallon", "imperial gallons"),
    _unit("volume", "US quart", _US_GALLON / 4, "quart", "quarts", "qt", "us quart", "us quarts"),
    _unit("volume", "US pint", _US_GALLON / 8, "pint", "pints", "pt", "us pint", "us pints"),
    _unit("volume", "UK pint", _UK_GALLON / 8, "uk pint", "uk pints", "imperial pint", "imperial pints"),
    _unit("volume", "cup", 0.2365882365, "cups", "us cup", "us cups"),
    _unit("volume", "fluid ounce", _US_FLUID_OUNCE, "fl oz", "floz", "fluid ounces", "fl. oz", "fl ounce",
          "fl ounces", "us fluid ounce", "us fluid ounces"),
    _unit("volume", "tablespoon", _US_FLUID_OUNCE / 2, "tbsp", "tbs", "tablespoons"),
    _unit("volume", "teaspoon", _US_FLUID_OUNCE / 6, "tsp", "teaspoons"),
    # speed (metres per second)
    _unit("speed", "kilometre per hour", 1000 / 3600, "km/h", "kmh", "kmph", "kph", "km/hr", "km per hour",
          "kms per hour", "kilometers per hour", "kilometres per hour", "kilometer per hour",
          plural="kilometres per hour"),
    _unit("speed", "mile per hour", _MILE / 3600, "mph", "mi/h", "miles per hour", "miles an hour",
          plural="miles per hour"),
    _unit("speed", "metre per second", 1.0, "m/s", "mps", "meters per second", "metres per second",
          "meter per second", plural="metres per second"),
    _unit("speed", "foot per second", _FOOT, "ft/s", "fps", "feet per second", plural="feet per second"),
    _unit("speed", "knot", 1852 / 3600, "knots", "kn", "kt", "kts"),
    # area (square metres)
    _unit("area", "square kilometre", 1e6, "km2", "km²", "sq km", "sqkm", "square kilometer", "square kilometers",
          "square kilometres", "square km"),
    _unit("area", "square metre", 1.0, "m2", "m²", "sq m", "sqm", "square meter", "square meters", "square metres",
          "sq mtr", "sq meter", "sq meters", "sq metres", "sq metre"),
    _unit("area", "square centimetre", 1e-4, "cm2", "cm²", "sq cm", "square centimeter", "square centimeters",
          "square centimetres"),
    _unit("area", "square mile", _MILE**2, "mi2", "mi²", "sq mi", "square miles", "sq mile", "sq miles"),
    _unit("area", "square yard", _YARD**2, "yd2", "yd²", "sq yd", "sq yds", "square yards", "sq yard",
          "sq yards"),
    _unit("area", "square foot", _FOOT**2, "ft2", "ft²", "sq ft", "sqft", "square feet", "sq feet", "sq foot",
          plural="square feet"),
    _unit("area", "square inch", _INCH**2, "in2", "in²", "sq in", "square inches", plural="square inches"),
    _unit("area", "acre", 4046.8564224, "acres", "ac"),
    _unit("area", "hectare", 1e4, "hectares", "ha"),
    # time (seconds)
    _unit("time", "millisecond", 0.001, "ms", "msec", "milliseconds"),
    _unit("time", "second", 1.0, "s", "sec", "secs", "seconds"),
    _unit("time", "minute", 60.0, "min", "mins", "minutes"),
    _unit("time", "hour", 3600.0, "h", "hr", "hrs", "hours"),
    _unit("time", "day", _DAY, "d", "days"),
    _unit("time", "week", 7 * _DAY, "wk", "wks", "weeks"),
    _unit("time", "fortnight", 14 * _DAY, "fortnights"),
    _unit("time", "month", _YEAR / 12, "months", "mo", "mos"),
    _unit("time", "year", _YEAR, "yr", "yrs", "years"),
    _unit("time", "decade", 10 * _YEAR, "decades"),
    _unit("time", "century", 100 * _YEAR, "centuries", plural="centuries"),
    # data size (bytes): KB, MB, GB are 1,000s; KiB, MiB, GiB are 1,024s
    _unit("data", "bit", 0.125, "bits", "b"),
    _unit("data", "byte", 1.0, "bytes", "B"),
    _unit("data", "kilobit", 125.0, "kbit", "kbits", "kb", "kilobits"),
    _unit("data", "megabit", 125e3, "mbit", "mbits", "mb", "megabits"),
    _unit("data", "gigabit", 125e6, "gbit", "gbits", "gb", "gigabits"),
    _unit("data", "kilobyte", 1e3, "KB", "kbyte", "kbytes", "kilobytes"),
    _unit("data", "megabyte", 1e6, "MB", "mbyte", "mbytes", "megabytes", "meg", "megs"),
    _unit("data", "gigabyte", 1e9, "GB", "gbyte", "gbytes", "gigabytes", "gig", "gigs"),
    _unit("data", "terabyte", 1e12, "TB", "tbyte", "tbytes", "terabytes", "tb"),
    _unit("data", "petabyte", 1e15, "PB", "petabytes", "pb"),
    _unit("data", "kibibyte", 1024.0, "KiB", "kib", "kibibytes"),
    _unit("data", "mebibyte", 1024.0**2, "MiB", "mib", "mebibytes"),
    _unit("data", "gibibyte", 1024.0**3, "GiB", "gib", "gibibytes"),
    _unit("data", "tebibyte", 1024.0**4, "TiB", "tib", "tebibytes"),
]  # fmt: skip

#: Short forms where capital letters matter: "MB" is megabytes, "mb" megabits ("Mb" too).
_CASE_SENSITIVE: dict[str, Unit] = {}
_NAMES: dict[str, Unit] = {}
for _found, _aliases in _UNITS:
    for _alias in (_found.name, _found.plural, *_aliases):
        if any(ch.isupper() for ch in _alias) and _alias not in (_found.name, _found.plural):
            _CASE_SENSITIVE[_alias] = _found
        else:
            _NAMES.setdefault(_alias.lower(), _found)
# In everyday speech "mb", "gb", "tb" and "kb" mean bytes; only "Mb"/"Mbit" (capital M, small b) mean bits.
for _short, _full in (("kb", "kilobyte"), ("mb", "megabyte"), ("gb", "gigabyte"), ("tb", "terabyte")):
    _NAMES[_short] = next(found for found, _ in _UNITS if found.name == _full)
for _short, _full in (("Kb", "kilobit"), ("Mb", "megabit"), ("Gb", "gigabit")):
    _CASE_SENSITIVE[_short] = next(found for found, _ in _UNITS if found.name == _full)

KINDS = ("length", "weight", "temperature", "volume", "speed", "area", "time", "data")
_KIND_WORDS = {"weight": "a weight", "temperature": "a temperature", "data": "a data size", "time": "a time",
               "length": "a length", "volume": "a volume", "speed": "a speed", "area": "an area"}  # fmt: skip

NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "hundred": 100, "a hundred": 100, "one hundred": 100, "thousand": 1000,
    "a thousand": 1000, "one thousand": 1000, "half": 0.5, "half a": 0.5, "a half": 0.5, "a quarter": 0.25,
    "quarter": 0.25, "a dozen": 12, "dozen": 12,
}  # fmt: skip
_SCALES = {"thousand": 1e3, "k": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "crores": 1e7,
           "million": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9}  # fmt: skip


def find_unit(text: str) -> Unit | None:
    """The unit named by ``text`` ("km", "Kilometres", "degrees F", "fl oz"), or None."""
    raw = " ".join(text.replace("’", "'").split()).strip(" .,?!")
    raw = re.sub(r"^(?:a|an|one|the|per)\s+", "", raw, flags=re.IGNORECASE)
    if raw in _CASE_SENSITIVE:
        return _CASE_SENSITIVE[raw]
    lowered = raw.lower().replace("sq. ", "sq ")
    lowered = re.sub(r"^(?:degrees?|deg)\s*(?=[cfk]$|celsius|fahrenheit|kelvin|centigrade)", "degrees ", lowered)
    for candidate in (lowered, lowered.rstrip("s"), re.sub(r"es$", "", lowered)):
        found = _NAMES.get(candidate)
        if found is not None:
            return found
    return None


def parse_amount(text: str) -> float | None:
    """A number from "5", "1,500", "2.5", "1.5 lakh", "a", "half a" or "twenty", or None."""
    cleaned = " ".join(text.lower().split()).strip()
    if not cleaned:
        return None
    if cleaned in NUMBER_WORDS:
        return float(NUMBER_WORDS[cleaned])
    match = re.fullmatch(r"(-?\d{1,3}(?:,\d{2,3})+|-?\d+(?:\.\d+)?|-?\.\d+)\s*([a-z]+)?", cleaned)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    scale = match.group(2)
    if scale:
        if scale not in _SCALES:
            return None
        value *= _SCALES[scale]
    return value


def convert(value: float, source: Unit, target: Unit) -> float:
    """``value`` in ``source`` units, in ``target`` units. Raises :class:`SkillError` for different kinds."""
    if source.kind != target.kind:
        raise SkillError(
            f"I can't convert {_KIND_WORDS[source.kind]} ({source.plural}) into "
            f"{_KIND_WORDS[target.kind]} ({target.plural})."
        )
    if source.kind == "temperature":
        return _from_celsius(_to_celsius(value, source), target)
    return value * source.factor / target.factor


def _to_celsius(value: float, unit: Unit) -> float:
    if unit.name == "degree Fahrenheit":
        return (value - 32) * 5 / 9
    if unit.name == "kelvin":
        return value - 273.15
    return value


def _from_celsius(value: float, unit: Unit) -> float:
    if unit.name == "degree Fahrenheit":
        return value * 9 / 5 + 32
    if unit.name == "kelvin":
        return value + 273.15
    return value


def format_number(value: float) -> str:
    """A friendly number: "1,609.34", "3.11", "0.0254", "9.46 trillion", "1.2 × 10^-9"."""
    if value == 0:
        return "0"
    size = abs(value)
    if size >= 1e15 or size < 1e-6:
        mantissa, exponent = f"{value:.3e}".split("e")
        return f"{float(mantissa):g} × 10^{int(exponent)}"
    if size >= 1e9:
        for scale, word in ((1e12, "trillion"), (1e9, "billion")):
            if size >= scale:
                return f"{value / scale:.3g} {word}"
    if size >= 1:
        text = f"{value:,.2f}"
    else:
        digits = 2 - math.floor(math.log10(size))  # three significant figures
        text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _name(unit: Unit, value: float) -> str:
    """ "1 foot", "2 feet" (by the number as it is shown, so 0.9999999 feet is "1 foot")."""
    return unit.name if format_number(abs(value)) == "1" else unit.plural


@skill(
    name="convert_units",
    description=(
        "Convert a measurement between units, offline and exactly: length (km, miles, feet, inches), "
        "weight (kg, pounds, grams, ounces), temperature (Celsius, Fahrenheit, Kelvin), volume (litres, "
        "gallons, cups, ml), speed (km/h, mph, knots), area (acres, hectares, square feet), time "
        "(seconds to years) and data size (MB, GB, TB). For money use convert_currency."
    ),
    parameters={
        "type": "object",
        "properties": {
            "value": {"type": "number", "description": "The amount to convert, e.g. 5."},
            "from_unit": {"type": "string", "description": "The unit it is in, e.g. 'km' or 'fahrenheit'."},
            "to_unit": {"type": "string", "description": "The unit wanted, e.g. 'miles' or 'celsius'."},
        },
        "required": ["value", "from_unit", "to_unit"],
    },
)
def convert_units(value: float, from_unit: str, to_unit: str) -> str:
    source = _known_unit(from_unit)
    target = _known_unit(to_unit)
    if not math.isfinite(value):
        raise SkillError("That number is too big for me to convert.")
    result = convert(float(value), source, target)
    if not math.isfinite(result):
        raise SkillError("That number is too big for me to convert.")
    reply = f"{format_number(value)} {_name(source, value)} is {format_number(result)} {_name(target, result)}"
    if source.kind == "data" and _is_decimal_bytes(source) and _is_decimal_bytes(target) and source != target:
        binary = value * _binary(source) / _binary(target)
        reply += f" (or {format_number(binary)} the way Windows counts, in 1,024s)"
    reply += "."
    if source.kind == "temperature" and source.name == "kelvin" and value < 0:
        reply += " (Nothing can be colder than 0 kelvin, so that temperature can't really happen.)"
    return reply


def _known_unit(said: str) -> Unit:
    found = find_unit(said)
    if found is None:
        raise SkillError(
            f'I don\'t know the unit "{said.strip()}". Try a common one, for example: '
            "km, miles, kg, pounds, celsius, fahrenheit, litres, gallons, mph, acres, hours or GB."
        )
    return found


def _is_decimal_bytes(unit: Unit) -> bool:
    return unit.name in ("byte", "kilobyte", "megabyte", "gigabyte", "terabyte", "petabyte")


def _binary(unit: Unit) -> float:
    """The size Windows means by KB, MB, GB...: 1,024 to the power of the prefix."""
    steps = ("byte", "kilobyte", "megabyte", "gigabyte", "terabyte", "petabyte").index(unit.name)
    return 1024.0**steps
