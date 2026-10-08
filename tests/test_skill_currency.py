"""Currency conversion with fake exchange rate services (the tests never use the internet)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from neon.skills import SkillRegistry, _http
from neon.skills import currency as module

FRANKFURTER = {"amount": 1.0, "base": "USD", "date": "2026-10-07", "rates": {"INR": 88.123}}
OPEN_ER_API = {"result": "success", "base_code": "AED", "time_last_update_utc": "Wed, 07 Oct 2026 00:02:31 +0000",
               "rates": {"INR": 23.99, "USD": 0.2723}}  # fmt: skip


class FakeRates:
    """Answers Frankfurter and open.er-api.com requests, and records them."""

    def __init__(self, frankfurter: Any = FRANKFURTER, open_er_api: Any = OPEN_ER_API) -> None:
        self.frankfurter = frankfurter
        self.open_er_api = open_er_api
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float = 8.0) -> Any:
        self.urls.append(url)
        answer = self.frankfurter if url.startswith(module.FRANKFURTER_URL) else self.open_er_api
        assert url.startswith((module.FRANKFURTER_URL, module.OPEN_ER_API_URL))
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def rates(monkeypatch: pytest.MonkeyPatch) -> FakeRates:
    fake = FakeRates()
    monkeypatch.setattr(_http, "get_json", fake)
    return fake


def test_usd_to_inr(registry: SkillRegistry, rates: FakeRates) -> None:
    result = registry.execute("convert_currency", {"amount": 100, "from_currency": "usd", "to_currency": "rupees"})
    assert result.ok
    assert result.output == (
        "100 US dollars is about 8,812.30 Indian rupees "
        "(1 USD = 88.12 INR; rate of 7 October 2026 from the European Central Bank via Frankfurter)."
    )
    assert parse_qs(urlsplit(rates.urls[0]).query) == {"from": ["USD"], "to": ["INR"]}
    assert len(rates.urls) == 1
    assert not registry.get("convert_currency").action  # type: ignore[union-attr]


def test_the_amount_defaults_to_one(registry: SkillRegistry, rates: FakeRates) -> None:
    result = registry.execute("convert_currency", {"from_currency": "$", "to_currency": "₹"})
    assert result.output.startswith("1 US dollar is about 88.12 Indian rupees")


def test_a_currency_the_ecb_does_not_publish_uses_the_second_service(registry: SkillRegistry, rates: FakeRates) -> None:
    rates.frankfurter = _http.NotFound("404")
    result = registry.execute("convert_currency", {"amount": 50, "from_currency": "dirhams", "to_currency": "inr"})
    assert result.output == (
        "50 UAE dirhams is about 1,199.50 Indian rupees "
        "(1 AED = 23.99 INR; rate of 7 October 2026 from open.er-api.com)."
    )
    assert rates.urls[1] == f"{module.OPEN_ER_API_URL}/AED"


def test_when_frankfurter_is_down_the_second_service_answers(registry: SkillRegistry, rates: FakeRates) -> None:
    rates.frankfurter = _http.Unavailable("timed out")
    rates.open_er_api = {**OPEN_ER_API, "base_code": "USD", "rates": {"INR": 88.0}}
    result = registry.execute("convert_currency", {"amount": 2, "from_currency": "USD", "to_currency": "INR"})
    assert result.output.startswith("2 US dollars is about 176 Indian rupees (1 USD = 88 INR;")


def test_frankfurter_without_the_currency(registry: SkillRegistry, rates: FakeRates) -> None:
    rates.frankfurter = {"amount": 1.0, "base": "USD", "date": "2026-10-07", "rates": {}}
    rates.open_er_api = {**OPEN_ER_API, "rates": {"PKR": 280.5}}
    result = registry.execute("convert_currency", {"amount": 1, "from_currency": "usd", "to_currency": "pkr"})
    assert "about 280.50 Pakistani rupees" in result.output


def test_no_service_knows_the_rate(registry: SkillRegistry, rates: FakeRates) -> None:
    rates.frankfurter = _http.NotFound("404")
    rates.open_er_api = {"result": "error", "error-type": "unsupported-code"}
    result = registry.execute("convert_currency", {"amount": 1, "from_currency": "xyz", "to_currency": "inr"})
    assert result.output == (
        "Error: I couldn't find an exchange rate between XYZ and INR. Check the currency names and try again."
    )


def test_no_internet(registry: SkillRegistry) -> None:
    result = registry.execute("convert_currency", {"amount": 100, "from_currency": "usd", "to_currency": "inr"})
    assert not result.ok
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_odd_answers_count_as_no_answer(registry: SkillRegistry, rates: FakeRates) -> None:
    rates.frankfurter = ["odd"]
    rates.open_er_api = "odd"
    result = registry.execute("convert_currency", {"amount": 1, "from_currency": "usd", "to_currency": "inr"})
    assert result.output == f"Error: {module.NO_INTERNET}"


def test_the_same_currency(registry: SkillRegistry, rates: FakeRates) -> None:
    result = registry.execute("convert_currency", {"amount": 5, "from_currency": "dollars", "to_currency": "USD"})
    assert result.output == "5 US dollars is 5 US dollars."
    assert rates.urls == []


def test_an_unknown_currency(registry: SkillRegistry, rates: FakeRates) -> None:
    result = registry.execute("convert_currency", {"amount": 5, "from_currency": "space bucks", "to_currency": "inr"})
    assert result.output.startswith('Error: I don\'t know the currency "space bucks".')


@pytest.mark.parametrize(
    ("said", "code"),
    [("usd", "USD"), ("US Dollars", "USD"), ("$", "USD"), ("rupees", "INR"), ("Rs", "INR"), ("₹", "INR"),
     ("euros", "EUR"), ("€", "EUR"), ("pounds", "GBP"), ("yen", "JPY"), ("dirham", "AED"), ("XOF", "XOF")],
)  # fmt: skip
def test_find_currency(said: str, code: str) -> None:
    found = module.find_currency(said)
    assert found is not None and found.code == code


def test_known_currency_is_stricter_than_any_three_letters() -> None:
    assert module.is_known_currency("inr") and module.is_known_currency("euros")
    assert not module.is_known_currency("cat")
    assert not module.is_known_currency("km")


@pytest.mark.parametrize(
    ("said", "day"),
    [("2026-10-07", "7 October 2026"), ("Wed, 07 Oct 2026 00:02:31 +0000", "7 October 2026"), ("soon", "soon"),
     ("", "today")],
)  # fmt: skip
def test_rate_day(said: str, day: str) -> None:
    assert module._day(said) == day
