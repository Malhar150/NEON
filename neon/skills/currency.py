"""Skill: convert money between currencies with today's exchange rates (free, no account or key).

The rates come from Frankfurter (the European Central Bank's daily reference
rates). For a currency the ECB doesn't publish (UAE dirhams, Pakistani rupees
and others), or when Frankfurter doesn't answer, Neon asks open.er-api.com
instead. The reply always says the date of the rate and where it came from.
Without the internet, it says so plainly. :func:`find_currency` understands
names, codes and symbols ("usd", "dollars", "rupees", "€"); the router uses
it to spot commands such as "100 usd to inr" (see :mod:`neon.core.router`).
"""

from __future__ import annotations

import logging
import math
import re
import urllib.parse
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime

from neon.skills import _http
from neon.skills.registry import SkillError, skill
from neon.skills.units import format_number

log = logging.getLogger(__name__)

FRANKFURTER_URL = "https://api.frankfurter.app/latest"
OPEN_ER_API_URL = "https://open.er-api.com/v6/latest"

NO_INTERNET = (
    "I couldn't get today's exchange rate because I couldn't reach the exchange rate service. "
    "Check that the computer is connected to the internet, then try again."
)


@dataclass(frozen=True)
class Currency:
    code: str
    name: str
    plural: str


def _currency(code: str, name: str, plural: str, *aliases: str) -> tuple[Currency, tuple[str, ...]]:
    return Currency(code, name, plural), aliases


_CURRENCIES = [
    _currency("USD", "US dollar", "US dollars", "$", "us$", "dollar", "dollars", "us dollar", "us dollars",
              "usd", "american dollar", "american dollars", "bucks", "buck"),
    _currency("INR", "Indian rupee", "Indian rupees", "₹", "rs", "rs.", "rupee", "rupees", "indian rupee",
              "indian rupees", "inr", "rupaye", "rupaiya", "rupay"),
    _currency("EUR", "euro", "euros", "€", "euro", "euros", "eur"),
    _currency("GBP", "British pound", "British pounds", "£", "pound", "pounds", "pound sterling", "pounds sterling",
              "sterling", "british pound", "british pounds", "uk pound", "uk pounds", "gbp", "quid"),
    _currency("JPY", "Japanese yen", "Japanese yen", "¥", "yen", "japanese yen", "jpy"),
    _currency("CNY", "Chinese yuan", "Chinese yuan", "yuan", "renminbi", "rmb", "chinese yuan", "cny"),
    _currency("AED", "UAE dirham", "UAE dirhams", "dirham", "dirhams", "uae dirham", "uae dirhams", "aed"),
    _currency("SAR", "Saudi riyal", "Saudi riyals", "riyal", "riyals", "saudi riyal", "saudi riyals", "sar"),
    _currency("QAR", "Qatari riyal", "Qatari riyals", "qatari riyal", "qatari riyals", "qar"),
    _currency("KWD", "Kuwaiti dinar", "Kuwaiti dinars", "kuwaiti dinar", "kuwaiti dinars", "kwd"),
    _currency("CAD", "Canadian dollar", "Canadian dollars", "c$", "canadian dollar", "canadian dollars", "cad"),
    _currency("AUD", "Australian dollar", "Australian dollars", "a$", "australian dollar", "australian dollars",
              "aud"),
    _currency("NZD", "New Zealand dollar", "New Zealand dollars", "new zealand dollar", "new zealand dollars",
              "nzd"),
    _currency("SGD", "Singapore dollar", "Singapore dollars", "s$", "singapore dollar", "singapore dollars", "sgd"),
    _currency("HKD", "Hong Kong dollar", "Hong Kong dollars", "hk$", "hong kong dollar", "hong kong dollars",
              "hkd"),
    _currency("CHF", "Swiss franc", "Swiss francs", "swiss franc", "swiss francs", "franc", "francs", "chf"),
    _currency("SEK", "Swedish krona", "Swedish kronor", "swedish krona", "swedish kronor", "sek"),
    _currency("NOK", "Norwegian krone", "Norwegian kroner", "norwegian krone", "norwegian kroner", "nok"),
    _currency("DKK", "Danish krone", "Danish kroner", "danish krone", "danish kroner", "dkk"),
    _currency("PKR", "Pakistani rupee", "Pakistani rupees", "pakistani rupee", "pakistani rupees", "pkr"),
    _currency("NPR", "Nepalese rupee", "Nepalese rupees", "nepalese rupee", "nepalese rupees", "nepali rupee",
              "nepali rupees", "npr"),
    _currency("LKR", "Sri Lankan rupee", "Sri Lankan rupees", "sri lankan rupee", "sri lankan rupees", "lkr"),
    _currency("BDT", "Bangladeshi taka", "Bangladeshi taka", "taka", "bangladeshi taka", "bdt"),
    _currency("THB", "Thai baht", "Thai baht", "baht", "thai baht", "thb"),
    _currency("MYR", "Malaysian ringgit", "Malaysian ringgit", "ringgit", "malaysian ringgit", "myr"),
    _currency("IDR", "Indonesian rupiah", "Indonesian rupiah", "rupiah", "indonesian rupiah", "idr"),
    _currency("PHP", "Philippine peso", "Philippine pesos", "philippine peso", "philippine pesos", "php"),
    _currency("KRW", "South Korean won", "South Korean won", "won", "korean won", "south korean won", "krw"),
    _currency("RUB", "Russian ruble", "Russian rubles", "ruble", "rubles", "rouble", "roubles", "russian ruble",
              "russian rubles", "rub"),
    _currency("TRY", "Turkish lira", "Turkish lira", "lira", "turkish lira", "try"),
    _currency("ZAR", "South African rand", "South African rand", "rand", "south african rand", "zar"),
    _currency("BRL", "Brazilian real", "Brazilian reais", "real", "reais", "brazilian real", "brazilian reais",
              "brl"),
    _currency("MXN", "Mexican peso", "Mexican pesos", "mexican peso", "mexican pesos", "peso", "pesos", "mxn"),
    _currency("ILS", "Israeli shekel", "Israeli shekels", "shekel", "shekels", "israeli shekel", "ils"),
    _currency("PLN", "Polish zloty", "Polish zloty", "zloty", "polish zloty", "pln"),
    _currency("CZK", "Czech koruna", "Czech koruna", "koruna", "czech koruna", "czk"),
    _currency("HUF", "Hungarian forint", "Hungarian forints", "forint", "forints", "hungarian forint", "huf"),
    _currency("EGP", "Egyptian pound", "Egyptian pounds", "egyptian pound", "egyptian pounds", "egp"),
    _currency("NGN", "Nigerian naira", "Nigerian naira", "naira", "nigerian naira", "ngn"),
    _currency("KES", "Kenyan shilling", "Kenyan shillings", "kenyan shilling", "kenyan shillings", "kes"),
    _currency("VND", "Vietnamese dong", "Vietnamese dong", "dong", "vietnamese dong", "vnd"),
    _currency("OMR", "Omani rial", "Omani rials", "omani rial", "omani rials", "omr"),
    _currency("BHD", "Bahraini dinar", "Bahraini dinars", "bahraini dinar", "bahraini dinars", "bhd"),
]  # fmt: skip

_NAMES: dict[str, Currency] = {}
_CODES: dict[str, Currency] = {}
for _found, _aliases in _CURRENCIES:
    _CODES[_found.code] = _found
    for _alias in (_found.name, _found.plural, *_aliases):
        _NAMES.setdefault(_alias.lower(), _found)


def find_currency(text: str) -> Currency | None:
    """The currency named by ``text`` ("usd", "US dollars", "rupees", "€", "INR"), or None."""
    raw = " ".join(text.replace("’", "'").split()).strip(" ,?!").lower()
    raw = re.sub(r"^(?:a|an|one|the|in|into)\s+", "", raw)
    if raw in _NAMES:
        return _NAMES[raw]
    if raw.upper() in _CODES:
        return _CODES[raw.upper()]
    if re.fullmatch(r"[a-z]{3}", raw):  # any other ISO code ("XOF"): the rate services may know it
        return Currency(raw.upper(), raw.upper(), raw.upper())
    return None


def is_known_currency(text: str) -> bool:
    """True for a name, symbol or listed code (not just any three letters): used by the router."""
    raw = " ".join(text.replace("’", "'").split()).strip(" ,?!").lower()
    raw = re.sub(r"^(?:a|an|one|the)\s+", "", raw)
    return raw in _NAMES or raw.upper() in _CODES


@dataclass(frozen=True)
class Rate:
    """How many of one currency one unit of another buys, on which day, from whom."""

    value: float
    day: str
    source: str


def frankfurter_rate(base: str, target: str) -> Rate | None:
    """The ECB rate from Frankfurter, or None when it doesn't publish one of the currencies."""
    query = urllib.parse.urlencode({"from": base, "to": target})
    try:
        data = _http.get_json(f"{FRANKFURTER_URL}?{query}")
    except _http.NotFound:
        return None
    rate = (data.get("rates") or {}).get(target)
    if not isinstance(rate, (int, float)) or isinstance(rate, bool) or not rate > 0:
        return None
    return Rate(float(rate), _day(str(data.get("date") or "")), "the European Central Bank via Frankfurter")


def open_er_api_rate(base: str, target: str) -> Rate | None:
    """The rate from open.er-api.com, or None when it doesn't know one of the currencies."""
    try:
        data = _http.get_json(f"{OPEN_ER_API_URL}/{urllib.parse.quote(base)}")
    except _http.NotFound:
        return None
    if data.get("result") != "success":
        return None
    rate = (data.get("rates") or {}).get(target)
    if not isinstance(rate, (int, float)) or isinstance(rate, bool) or not rate > 0:
        return None
    updated = str(data.get("time_last_update_utc") or "")
    return Rate(float(rate), _day(updated), "open.er-api.com")


def get_rate(base: str, target: str) -> Rate | None:
    """Today's rate from the first service that has it. Raises :class:`_http.Unavailable` when none answers."""
    problems = 0
    for source in (frankfurter_rate, open_er_api_rate):
        try:
            rate = source(base, target)
        except _http.Unavailable as exc:
            log.info("%s could not be reached: %s", source.__name__, exc)
            problems += 1
            continue
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log.info("%s sent something unexpected: %r", source.__name__, exc)
            problems += 1
            continue
        if rate is not None:
            return rate
    if problems == 2:
        raise _http.Unavailable("no exchange rate service answered")
    return None


def _day(text: str) -> str:
    """ "2026-10-07" or "Wed, 07 Oct 2026 00:02:31 +0000" -> "7 October 2026" (or the text as it came)."""
    text = text.strip()
    found: date | None = None
    try:
        found = date.fromisoformat(text[:10])
    except ValueError:
        try:
            found = parsedate_to_datetime(text).date()
        except (TypeError, ValueError, IndexError):
            found = None
    if found is None:
        return text or "today"
    return f"{found.day} {found:%B %Y}"


def _money(value: float) -> str:
    """ "8,312.40", "0.012", "1,000"."""
    if abs(value) >= 1:
        return f"{value:,.2f}".removesuffix(".00")
    return format_number(value)


@skill(
    name="convert_currency",
    description=(
        "Convert an amount of money between currencies with today's exchange rate from the internet, "
        "e.g. 100 USD to INR or 50 euros to rupees. Use it for any exchange rate or currency question "
        "instead of guessing."
    ),
    parameters={
        "type": "object",
        "properties": {
            "amount": {"type": "number", "description": "How much money, e.g. 100 (default 1)."},
            "from_currency": {"type": "string", "description": "The currency it is in: a code or name, e.g. 'USD'."},
            "to_currency": {"type": "string", "description": "The currency wanted, e.g. 'INR' or 'rupees'."},
        },
        "required": ["from_currency", "to_currency"],
    },
)
def convert_currency(from_currency: str, to_currency: str, amount: float = 1.0) -> str:
    source = _known(from_currency)
    target = _known(to_currency)
    if not math.isfinite(amount) or abs(amount) > 1e15:
        raise SkillError("That amount is too big for me to convert.")
    if source.code == target.code:
        return f"{_money(amount)} {_name(source, amount)} is {_money(amount)} {_name(source, amount)}."
    try:
        rate = get_rate(source.code, target.code)
    except _http.Unavailable:
        raise SkillError(NO_INTERNET) from None
    if rate is None:
        raise SkillError(
            f"I couldn't find an exchange rate between {source.code} and {target.code}. "
            "Check the currency names and try again."
        )
    result = amount * rate.value
    return (
        f"{_money(amount)} {_name(source, amount)} is about {_money(result)} {_name(target, result)} "
        f"(1 {source.code} = {format_number(rate.value)} {target.code}; rate of {rate.day} from {rate.source})."
    )


def _known(said: str) -> Currency:
    found = find_currency(said)
    if found is None:
        raise SkillError(
            f'I don\'t know the currency "{said.strip()}". Use its name or its three-letter code, '
            "for example: USD, INR, EUR or GBP."
        )
    return found


def _name(currency: Currency, amount: float) -> str:
    return currency.name if _money(abs(amount)) == "1" else currency.plural
