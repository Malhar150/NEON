"""Unit conversion: offline, exact, and in plain words."""

from __future__ import annotations

import pytest

from neon.skills import SkillRegistry
from neon.skills import units as module


@pytest.mark.parametrize(
    ("value", "source", "target", "reply"),
    [
        (5, "km", "miles", "5 kilometres is 3.11 miles."),
        (100, "fahrenheit", "celsius", "100 degrees Fahrenheit is 37.78 degrees Celsius."),
        (-40, "°C", "°F", "-40 degrees Celsius is -40 degrees Fahrenheit."),
        (0, "celsius", "kelvin", "0 degrees Celsius is 273.15 kelvin."),
        (1, "pound", "grams", "1 pound is 453.59 grams."),
        (10, "kg", "lbs", "10 kilograms is 22.05 pounds."),
        (1, "mile", "feet", "1 mile is 5,280 feet."),
        (6, "feet", "cm", "6 feet is 182.88 centimetres."),
        (1, "inch", "cm", "1 inch is 2.54 centimetres."),
        (5, "litres", "gallons", "5 litres is 1.32 US gallons."),
        (1, "cup", "ml", "1 cup is 236.59 millilitres."),
        (60, "mph", "km/h", "60 miles per hour is 96.56 kilometres per hour."),
        (1, "acre", "sq ft", "1 acre is 43,560 square feet."),
        (2, "hectares", "acres", "2 hectares is 4.94 acres."),
        (2, "hours", "minutes", "2 hours is 120 minutes."),
        (1, "week", "seconds", "1 week is 604,800 seconds."),
        (1, "GB", "MB", "1 gigabyte is 1,000 megabytes (or 1,024 the way Windows counts, in 1,024s)."),
        (100, "Mb", "MB", "100 megabits is 12.5 megabytes."),
        (1, "GiB", "MiB", "1 gibibyte is 1,024 mebibytes."),
        (1, "light year", "km", "1 light year is 9.46 trillion kilometres."),
        (1, "mm", "km", "1 millimetre is 0.000001 kilometres."),
        (12, "inches", "foot", "12 inches is 1 foot."),
    ],
)
def test_conversions(registry: SkillRegistry, value: float, source: str, target: str, reply: str) -> None:
    result = registry.execute("convert_units", {"value": value, "from_unit": source, "to_unit": target})
    assert result.ok, result.output
    assert result.output == reply
    assert not registry.get("convert_units").action  # type: ignore[union-attr]


def test_different_kinds_cannot_be_converted(registry: SkillRegistry) -> None:
    result = registry.execute("convert_units", {"value": 5, "from_unit": "kg", "to_unit": "celsius"})
    assert result.output == "Error: I can't convert a weight (kilograms) into a temperature (degrees Celsius)."


def test_an_unknown_unit(registry: SkillRegistry) -> None:
    result = registry.execute("convert_units", {"value": 3, "from_unit": "blorps", "to_unit": "km"})
    assert result.output.startswith('Error: I don\'t know the unit "blorps". Try a common one')


def test_a_number_given_as_text(registry: SkillRegistry) -> None:
    result = registry.execute("convert_units", {"value": "2.5", "from_unit": "km", "to_unit": "m"})
    assert result.output == "2.5 kilometres is 2,500 metres."


def test_too_big(registry: SkillRegistry) -> None:
    result = registry.execute("convert_units", {"value": 1e308, "from_unit": "light years", "to_unit": "mm"})
    assert result.output == "Error: That number is too big for me to convert."


def test_below_absolute_zero_is_pointed_out(registry: SkillRegistry) -> None:
    result = registry.execute("convert_units", {"value": -5, "from_unit": "kelvin", "to_unit": "celsius"})
    assert "can't really happen" in result.output


def test_works_without_internet(registry: SkillRegistry) -> None:
    # conftest makes every web service fail; conversions don't need any.
    assert registry.execute("convert_units", {"value": 1, "from_unit": "km", "to_unit": "m"}).ok


@pytest.mark.parametrize(
    ("said", "name"),
    [("km", "kilometre"), ("Kilometres", "kilometre"), ("kms", "kilometre"), ("a mile", "mile"),
     ("degrees F", "degree Fahrenheit"), ("°c", "degree Celsius"), ("deg c", "degree Celsius"),
     ("fl oz", "fluid ounce"), ("sq. ft", "square foot"), ("MB", "megabyte"), ("mb", "megabyte"),
     ("Mb", "megabit"), ("lbs", "pound"), ("ton", "tonne"), ("inches", "inch"), ("hrs", "hour")],
)  # fmt: skip
def test_find_unit(said: str, name: str) -> None:
    found = module.find_unit(said)
    assert found is not None and found.name == name


@pytest.mark.parametrize("said", ["", "blorps", "rupees", "volume", "degrees"])
def test_find_unit_unknown(said: str) -> None:
    assert module.find_unit(said) is None


@pytest.mark.parametrize(
    ("said", "value"),
    [("5", 5.0), ("1,500", 1500.0), ("1,50,000", 150000.0), ("2.5", 2.5), (".5", 0.5), ("a", 1.0),
     ("an", 1.0), ("twenty", 20.0), ("half a", 0.5), ("1.5 lakh", 150000.0), ("2 crore", 2e7),
     ("3k", 3000.0), ("1 million", 1e6), ("-40", -40.0)],
)  # fmt: skip
def test_parse_amount(said: str, value: float) -> None:
    assert module.parse_amount(said) == value


@pytest.mark.parametrize("said", ["", "lots", "5 apples", "1.2.3"])
def test_parse_amount_rejects(said: str) -> None:
    assert module.parse_amount(said) is None


@pytest.mark.parametrize(
    ("value", "text"),
    [(0, "0"), (3.10686, "3.11"), (5280, "5,280"), (0.0254, "0.0254"), (0.000123, "0.000123"),
     (9.4607e12, "9.46 trillion"), (2.5e9, "2.5 billion"), (1.2e-9, "1.2 × 10^-9"), (-40, "-40")],
)  # fmt: skip
def test_format_number(value: float, text: str) -> None:
    assert module.format_number(value) == text
