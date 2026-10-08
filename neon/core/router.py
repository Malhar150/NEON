"""The fast path: plain commands run at once, without asking the model.

:func:`route` recognizes a fixed set of phrasings ("open notepad", "volume
up", "set volume to 40", "next song", "lock my laptop", "play lofi on
youtube", "weather in Mumbai", "remind me in 20 minutes to drink water",
"set a timer for 5 minutes", "search the web for ...") and returns the skill
to run with its arguments. The agent runs
it straight away, so these commands are instant and work the same with any
model, even the offline mock provider. Anything else (questions, chat,
anything unusual) gives None and goes to the model as usual, which can call
the same skills itself.

The router only looks at the shape of a command. The skills decide what the
words mean (which app, which folder) and say plainly when they can't.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from neon.pc.places import folder_key, looks_like_address, looks_like_path, site_key
from neon.reminders.timeparse import TimeError, now, parse_clock, parse_duration, parse_when
from neon.skills.currency import is_known_currency
from neon.skills.distance import NOT_PLACES
from neon.skills.units import NUMBER_WORDS as AMOUNT_WORDS
from neon.skills.units import find_unit, parse_amount
from neon.skills.weather import clean_place as weather_clean_place

#: The most words an app, folder or site name may have ("open X").
MAX_NAME_WORDS = 6


@dataclass(frozen=True)
class Command:
    """A skill to run for a plain command, with its arguments."""

    skill: str
    arguments: dict[str, Any] = field(default_factory=dict)
    #: The model turns the skill's result into the answer (for web searches); the
    #: result itself is the reply when there is no model or it fails.
    explain: bool = False


_FLAGS = re.IGNORECASE
_POLITE_START = re.compile(
    r"^(?:(?:hey|hi|ok|okay|yo)\s+)?(?:neon\b[\s,:!.]*)?(?:(?:please|kindly)\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?(?:(?:please|kindly|just)\s+)?",
    _FLAGS,
)
_POLITE_END = re.compile(
    r"(?:[\s,]+(?:please|for\s+me|now|right\s+now|thanks|thank\s+you|neon))+$",
    _FLAGS,
)
_NUMBER = r"(?P<n>\d{1,3}|[a-z]+(?:[\s-][a-z]+)?)\s*(?:%|percent|per\s*cent)?"
_ARTICLE = r"(?:(?:the|my|this|your)\s+)?"
_COMPUTER = r"(?:laptop|computer|pc|machine|system|windows|device|workstation)"

_NUMBER_WORDS = {
    "zero": 0, "none": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100, "max": 100, "maximum": 100,
    "full": 100, "half": 50, "min": 0, "minimum": 0,
}  # fmt: skip
# Words that make "open ..." a sentence about something, not a command: "open source is great".
_NOT_A_NAME = re.compile(
    r"\b(?:is|are|was|were|be|means?|meant|does|did|do|how|why|what|when|where|which|who|and|then|if|"
    r"because|should|would|could|can|about)\b",
    _FLAGS,
)


def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(rf"^{text}$", _FLAGS)


Handler = Callable[[re.Match[str]], "Command | None"]
_RULES: list[tuple[re.Pattern[str], Handler]] = []


def _rule(*patterns: str) -> Callable[[Handler], Handler]:
    """Run the decorated handler for text that matches one of ``patterns`` (tried in order)."""

    def add(handler: Handler) -> Handler:
        for text in patterns:
            _RULES.append((_pattern(text), handler))
        return handler

    return add


# -- searching -------------------------------------------------------------------------------


@_rule(
    r"play\s+(?P<q>.+?)\s+on\s+youtube",
    r"(?:search|look\s+up|find)\s+(?:on\s+)?youtube\s+for\s+(?P<q>.+)",
    r"(?:search|look\s+up|find)\s+(?P<q>.+?)\s+on\s+youtube",
    r"youtube\s+(?:search\s+(?:for\s+)?)?(?P<q>.+)",
)
def _youtube(match: re.Match[str]) -> Command:
    return Command("search_in_browser", {"query": match.group("q").strip(), "site": "youtube"})


@_rule(
    r"(?:search|look\s+up)\s+(?:on\s+)?google\s+for\s+(?P<q>.+)",
    r"(?:search|look\s+up|find)\s+(?P<q>.+?)\s+on\s+google",
    r"google\s+(?:search\s+(?:for\s+)?)?(?P<q>.+)",
)
def _google(match: re.Match[str]) -> Command:
    query = match.group("q").strip()
    if match.group(0).lower().startswith("google") and site_key(f"google {query}"):
        return Command("open_website", {"site": f"google {query}"})  # "google maps" means the site
    return Command("search_in_browser", {"query": query, "site": "google"})


# -- answers from the internet ----------------------------------------------------------------
# After "search google/youtube for X" (which open the browser): these search without a browser,
# and the model answers from the results.

_WEB = r"(?:the\s+)?(?:web|internet|net)"


@_rule(
    rf"(?:search|look|check)\s+(?:on\s+)?{_WEB}\s+(?:for|about)\s+(?P<q>.+)",
    r"(?:search|look|check)\s+online\s+(?:for|about)\s+(?P<q>.+)",
    rf"(?:search|look\s+up|find|check)\s+(?:for\s+)?(?P<q>.+?)\s+(?:online|on\s+{_WEB})",
    rf"look\s+(?P<q>.+?)\s+up\s+(?:online|on\s+{_WEB})",
    r"(?:web|internet|online)\s+search\s+(?:for\s+)?(?P<q>.+)",
    rf"search\s+{_WEB}\s+(?P<q>.+)",
)
def _web_search(match: re.Match[str]) -> Command | None:
    query = match.group("q").strip().strip("\"'").strip()
    return Command("web_search", {"query": query}, explain=True) if query else None


_ASK = (
    r"(?:(?:what(?:'s|s|\s+is|\s+will)|how(?:'s|\s+is|\s+will)|tell\s+me|check|get|give\s+me|show(?:\s+me)?)\s+)?"
)
_DAY = r"(?:today|tonight|now|right\s+now|tomorrow|this\s+(?:morning|afternoon|evening))"
_WEATHER = r"(?:weather(?:\s+forecast|\s+report)?|forecast|temperature)"
_PLACE = r"(?P<place>[^?]+?)"
#: Words that make "<X> weather" something other than a place ("open weather", "I love rainy weather").
_NOT_A_PLACE = frozenset(
    {"what", "whats", "how", "hows", "the", "open", "close", "launch", "check", "get", "show", "tell", "search",
     "google", "find", "look", "play", "good", "bad", "nice", "great", "lovely", "awful", "today", "tomorrow",
     "my", "your", "our", "this", "that", "is", "it", "any", "i", "we", "you", "they", "love", "like", "hate",
     "such", "so", "very", "really", "hot", "cold", "rainy", "sunny", "windy", "cloudy", "crazy"}
)  # fmt: skip


@_rule(
    rf"{_ASK}(?:the\s+)?{_WEATHER}(?:\s+be)?(?:\s+like)?(?:\s+(?:for\s+)?(?P<d1>{_DAY}))?"
    rf"(?:\s+(?:in|for|at)\s+{_PLACE})?(?:\s+(?:going\s+to\s+)?be)?(?:\s+like)?(?:\s+(?:for\s+)?(?P<d2>{_DAY}))?",
    rf"{_ASK}(?:the\s+)?(?P<d1>today|tomorrow)(?:'s|s)\s+{_WEATHER}(?:\s+(?:in|for|at)\s+{_PLACE})?",
    rf"(?:will|is|does)\s+it\s+(?:going\s+to\s+|gonna\s+)?(?:rain|snow|be\s+(?:hot|cold|sunny|rainy|windy|cloudy))"
    rf"(?:\s+(?P<d1>{_DAY}))?(?:\s+(?:in|at)\s+{_PLACE})?(?:\s+(?P<d2>{_DAY}))?",
    rf"{_PLACE}(?:'s)?\s+{_WEATHER}(?:\s+(?:for\s+)?(?P<d2>{_DAY}))?",
)
def _weather(match: re.Match[str]) -> Command | None:
    groups = match.groupdict()
    place = (groups.get("place") or "").strip().strip("\"'").strip()
    if place:
        words = place.lower().replace("'", "").split()
        if len(words) > 5 or set(words) & _NOT_A_PLACE or _NOT_A_NAME.search(place) or re.search(r"\d", place):
            return None
    days = " ".join(filter(None, (groups.get("d1"), groups.get("d2")))).lower()
    arguments: dict[str, Any] = {"day": "tomorrow" if "tomorrow" in days else "today"}
    if place:
        arguments["place"] = place
    return Command("get_weather", arguments)


# -- distances, conversions and facts --------------------------------------------------------------
# Real answers instead of the model's guesses: the skills ask free services (or, for units, work
# it out on the computer). Anything that doesn't clearly fit goes to the model, which can call the
# same skills itself.

#: Words that make "<X>" something other than a place name ("how far is it from me to you").
_NOT_A_PLACE_WORD = frozenset(
    {"me", "my", "you", "your", "us", "our", "i", "it", "this", "that", "there", "them", "him", "her", "we",
     "they", "he", "she", "a", "an", "point", "points"}
)  # fmt: skip
_TRIP_MODES_NOT_BY_CAR = re.compile(
    r"\s+(?:by|on|in\s+a)\s+(?:train|rail|plane|air|flight|bus|bike|bicycle|cycle|boat|ship|ferry|foot|walk|walking)$"
    r"|\s+(?:walking|on\s+foot)$",
    _FLAGS,
)
_TRIP_TAIL = re.compile(
    r"\s+(?:by\s+(?:road|car)|driving|in\s+(?:a\s+)?(?:straight\s+line|car)|as\s+the\s+crow\s+flies|"
    r"in\s+(?P<unit>km|kms|kilometers|kilometres|miles))$",
    _FLAGS,
)


def _trip_place(text: str) -> bool:
    """True when ``text`` can be a place name ("Pune", "New York", "here"), not part of a sentence."""
    place = text.strip().strip("\"'").strip()
    if not place or len(place.split()) > MAX_NAME_WORDS or re.search(r"[\d?]", place):
        return False
    if not weather_clean_place(place):
        return True  # "here", "my city": the home city
    words = set(place.lower().replace("'", " ").split())
    if words & _NOT_A_PLACE_WORD or _NOT_A_NAME.search(place):
        return False
    return place.lower() not in NOT_PLACES and weather_clean_place(place).lower() not in NOT_PLACES


@_rule(
    r"(?:what(?:'s|s|\s+is)\s+)?(?:the\s+)?(?:(?:road|driving|travel|straight[\s-]line|aerial|air)\s+)?distance"
    r"(?:\s+in\s+(?P<unit>km|kms|kilometers|kilometres|miles))?\s+between\s+(?P<a>.+?)\s+and\s+(?P<b>.+)",
    r"(?:what(?:'s|s|\s+is)\s+)?(?:the\s+)?(?:(?:road|driving|travel|straight[\s-]line|aerial|air)\s+)?distance"
    r"(?:\s+in\s+(?P<unit>km|kms|kilometers|kilometres|miles))?\s+from\s+(?P<a>.+?)\s+to\s+(?P<b>.+)",
    r"how\s+far\s+(?:away\s+)?(?:is|are)\s+it\s+from\s+(?P<a>.+?)\s+to\s+(?P<b>.+)",
    r"how\s+far\s+(?:is\s+it\s+)?from\s+(?P<a>.+?)\s+to\s+(?P<b>.+)",
    r"how\s+far\s+(?:is|are)\s+(?P<b>.+?)\s+(?:away\s+)?from\s+(?P<a>.+)",
    r"how\s+long\s+(?:does|will|would)\s+it\s+take\s+(?:to\s+)?(?:drive|go|get|travel)\s+from\s+(?P<a>.+?)\s+to\s+(?P<b>.+)",
    r"how\s+long\s+(?:to|is\s+the\s+(?:drive|road\s+trip|journey\s+by\s+(?:car|road)))\s+(?:drive\s+)?from\s+(?P<a>.+?)"
    r"\s+to\s+(?P<b>.+)",
    r"how\s+(?:many|much)\s+(?P<unit>km|kms|kilometers|kilometres|miles)\s+(?:is\s+it\s+|is\s+|are\s+there\s+)?"
    r"(?:from\s+(?P<a>.+?)\s+to\s+(?P<b>.+)|between\s+(?P<a2>.+?)\s+and\s+(?P<b2>.+))",
    r"(?P<a>[^\d]+?)\s+to\s+(?P<b>[^\d]+?)\s+(?:road\s+|driving\s+)?distance",
)
def _distance(match: re.Match[str]) -> Command | None:
    groups = match.groupdict()
    start = (groups.get("a") or groups.get("a2") or "").strip()
    end = (groups.get("b") or groups.get("b2") or "").strip()
    unit = (groups.get("unit") or "").lower()
    places = []
    for place in (start, end):  # "how far is Pune from Mumbai by road": the words after the last place
        if _TRIP_MODES_NOT_BY_CAR.search(place):
            return None  # "by train", "by flight": the model (and the web) answer those
        tail = _TRIP_TAIL.search(place)
        while tail:
            unit = (tail.group("unit") or unit).lower()
            place = place[: tail.start()].strip()
            tail = _TRIP_TAIL.search(place)
        places.append(place)
    start, end = places
    if not (_trip_place(start) and _trip_place(end)):
        return None
    arguments: dict[str, Any] = {"origin": start.strip("\"'"), "destination": end.strip("\"'")}
    if unit == "miles":
        arguments["unit"] = "miles"
    return Command("get_distance", arguments)


# Facts from Wikipedia. Only clear shapes are taken: "who is the president of ..." (which may have
# changed) and "what is ..." (often an explanation, not a fact) go to the model.

_TOPIC_STOP = frozenset(
    {"the", "a", "an", "this", "that", "these", "those", "my", "your", "our", "his", "her", "their", "its", "it",
     "he", "she", "they", "we", "you", "i", "me", "there", "here", "calling", "speaking", "better", "best", "worse",
     "worst", "faster", "stronger", "richer", "taller", "smarter", "older", "younger", "winning", "playing",
     "going", "coming", "next", "first", "last", "neon", "or", "vs", "versus", "than", "more", "most", "not",
     "someone", "somebody", "anyone", "anybody", "everyone", "everybody", "nobody", "online", "free", "busy"}
)  # fmt: skip


def _topic(text: str, *, name_only: bool = False) -> str | None:
    """A Wikipedia topic from the command ("Narendra Modi", "India"), or None when it isn't one."""
    topic = text.strip().strip("\"'").strip()
    topic = re.sub(r"^the\s+(?=\w)", "", topic, flags=re.IGNORECASE) if not name_only else topic
    if not topic or len(topic.split()) > MAX_NAME_WORDS - 1 or "?" in topic or re.search(r"\d", topic):
        return None
    words = topic.lower().replace("'", " ").split()
    if topic.lower() in _TOPIC_STOP:
        return None
    if name_only and (words[0] in _TOPIC_STOP or not re.fullmatch(r"[^\W\d_][\w .'-]*", topic)):
        return None
    if set(words) & {"me", "my", "you", "your", "our", "us", "i"} or _NOT_A_NAME.search(topic):
        return None
    return topic


@_rule(
    r"(?:search|look\s+up|check)\s+(?:on\s+)?wikipedia\s+(?:for|about)\s+(?P<t>.+)",
    r"(?:search|look\s+up|find|check)\s+(?:for\s+)?(?P<t>.+?)\s+(?:on|in)\s+wikipedia",
    r"look\s+(?P<t>.+?)\s+up\s+(?:on|in)\s+wikipedia",
    r"what\s+does\s+wikipedia\s+say\s+about\s+(?P<t>.+)",
    r"(?:tell\s+me\s+about|who\s+is|who\s+was|what\s+is|what\s+was)\s+(?P<t>.+?)\s+(?:on|from|according\s+to)\s+wikipedia",
    r"wikipedia\s+(?:search\s+)?(?:for\s+|about\s+)?(?P<t>.+)",
)
def _wikipedia(match: re.Match[str]) -> Command | None:
    topic = match.group("t").strip().strip("\"'").strip()
    if not topic or len(topic.split()) > MAX_NAME_WORDS * 2:
        return None
    return Command("wikipedia", {"topic": topic}, explain=True)


@_rule(
    r"(?:what(?:'s|s|\s+is)\s+|tell\s+me\s+|name\s+)?(?:the\s+)?capital(?:\s+city)?\s+of\s+(?P<t>.+)",
    r"which\s+(?:city\s+)?is\s+the\s+capital(?:\s+city)?\s+of\s+(?P<t>.+)",
)
def _capital(match: re.Match[str]) -> Command | None:
    topic = _topic(match.group("t"))
    return None if topic is None else Command("wikipedia", {"topic": topic, "detail": "capital"})


@_rule(
    r"(?:what(?:'s|s|\s+is)\s+|tell\s+me\s+)?(?:the\s+)?(?:current\s+|total\s+)?population\s+of\s+(?P<t>.+)",
    r"how\s+many\s+people\s+(?:live|are\s+there|are\s+living|reside|stay)\s+in\s+(?P<t>.+)",
    r"how\s+(?:big|large)\s+is\s+the\s+population\s+of\s+(?P<t>.+)",
    r"(?:what(?:'s|s|\s+is)\s+)?(?P<t>[^\d?]+?)(?:'s|s')?\s+population",
)
def _population(match: re.Match[str]) -> Command | None:
    topic = _topic(match.group("t"))
    if topic is None or topic.lower() in ("world", "earth", "the world"):
        return None if topic is None else Command("wikipedia", {"topic": "World population", "detail": "summary"})
    return Command("wikipedia", {"topic": topic, "detail": "population"})


@_rule(r"(?:who\s+(?:is|was)|who's|whos)\s+(?P<t>.+)")
def _who_is(match: re.Match[str]) -> Command | None:
    topic = _topic(match.group("t"), name_only=True)
    return None if topic is None else Command("wikipedia", {"topic": topic}, explain=True)


# Units and money: "convert 5 km to miles", "100 usd to inr", "how many grams in a pound".

_AMOUNT_WORDS = "|".join(
    re.escape(word).replace(r"\ ", r"\s+") for word in sorted(AMOUNT_WORDS, key=len, reverse=True)
)
_V = (
    r"(?P<v>-?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s*(?:thousand|lakhs?|lacs?|crores?|million|billion|k|mn|bn)\b)?"
    rf"|(?:{_AMOUNT_WORDS})\b)"
)
_TO = r"(?:to|into|in|=|equals|is\s+how\s+many|is\s+how\s+much\s+in|in\s+terms\s+of)"
_RATE_WORDS = re.compile(r"(?:\s+(?:rate|exchange\s+rate|conversion|today|now|currently|right\s+now))+$", _FLAGS)


@_rule(
    rf"convert\s+{_V}\s*(?P<a>.+?)\s+(?:to|into|in)\s+(?P<b>.+)",
    rf"(?:what(?:'s|s|\s+is|\s+are)|how\s+much\s+(?:is|are))\s+{_V}\s*(?P<a>.+?)\s+(?:to|into|in)\s+(?P<b>.+)",
    rf"how\s+many\s+(?P<b>.+?)\s+(?:are\s+there\s+|are\s+|is\s+there\s+)?(?:in|is|are|make|makes|equals?|for)\s+"
    rf"{_V}\s*(?P<a>.+)",
    rf"(?:convert\s+|what(?:'s|s|\s+is)\s+|how\s+much\s+is\s+)?(?P<sym>[$€£¥₹])\s*{_V}\s+(?:to|into|in)\s+(?P<b>.+)",
    rf"{_V}\s*(?P<a>.+?)\s+{_TO}\s+(?P<b>.+)",
    r"(?:convert\s+|what(?:'s|s|\s+is)\s+(?:the\s+)?)?(?P<a>[^\d]+?)\s+(?:to|in|into|vs|versus)\s+(?P<b>[^\d]+?)",
)
def _convert(match: re.Match[str]) -> Command | None:
    groups = match.groupdict()
    said = groups.get("v")
    amount = parse_amount(said) if said else 1.0
    if amount is None:
        return None
    source = (groups.get("sym") or groups.get("a") or "").strip()
    target = _RATE_WORDS.sub("", (groups.get("b") or "").strip()).strip()
    if not source or not target:
        return None
    if said is not None and not groups.get("sym"):
        units = find_unit(source), find_unit(target)
        if units[0] is not None and units[1] is not None and units[0].kind == units[1].kind:
            return Command("convert_units", {"value": amount, "from_unit": source, "to_unit": target})
    if is_known_currency(source) and is_known_currency(target):
        return Command("convert_currency", {"amount": amount, "from_currency": source, "to_currency": target})
    return None


# -- reminders, timers and alarms -------------------------------------------------------------

_ITEMS = r"(?:reminders?|timers?|alarms?)"
_CANCEL = r"(?:cancel|delete|remove|clear|stop|turn\s+off|switch\s+off|dismiss)"
_THE = r"(?:(?:the|my|that|this)\s+)?"


def _is_time(text: str) -> bool:
    """True when ``text`` is a time ("in 20 minutes", "at 6pm"), even one that has passed."""
    try:
        parse_when(text, now())
    except TimeError as exc:
        return exc.understood
    return True


@_rule(r"remind\s+me\s+(?P<rest>.+)")
def _remind(match: re.Match[str]) -> Command | None:
    rest = match.group("rest").strip()
    # "remind me in 20 minutes to drink water", "remind me at 6pm to call mom"
    for split in re.finditer(r"\s+(?:to|that|about|of)\s+", rest):
        when, text = rest[: split.start()], rest[split.end() :]
        if _is_time(when):
            return Command("set_reminder", {"text": text.strip(), "when": when.strip()})
    # "remind me to drink water in 20 minutes", "remind me to call mom at 6pm"
    said = re.match(r"(?:to|that|about|of)\s+(?P<body>.+)", rest)
    if said:
        body = said.group("body")
        for split in re.finditer(r"\s+(?=(?:in|at|after|tomorrow|tonight|today|on|this|by|next)\b)", body):
            text, when = body[: split.start()], body[split.end() :]
            if _is_time(when):
                return Command("set_reminder", {"text": text.strip(), "when": when.strip()})
    if _is_time(rest):  # "remind me in 20 minutes": the skill asks what about
        return Command("set_reminder", {"text": "", "when": rest})
    return None


@_rule(
    rf"(?:list|show|tell|read|check|give|see)(?:\s+me)?(?:\s+all(?:\s+of)?)?\s+(?:my\s+|the\s+)?{_ITEMS}"
    rf"(?:(?:\s*,\s*|\s+and\s+|\s+or\s+){_ITEMS})*",
    rf"what\s+(?:are\s+)?(?:my\s+)?{_ITEMS}(?:\s+(?:do\s+i\s+have|have\s+i\s+(?:got|set)|are\s+(?:there|set|on)|did\s+i\s+set))?",
    rf"(?:do\s+i\s+have|have\s+i\s+got|are\s+there)\s+any\s+{_ITEMS}(?:\s+set)?",
    rf"any\s+{_ITEMS}(?:\s+set)?",
    rf"(?:my\s+)?{_ITEMS}",
)
def _list_reminders(match: re.Match[str]) -> Command:
    return Command("list_reminders")


@_rule(
    rf"{_CANCEL}\s+(?:all|every|each)(?:\s+(?:of\s+)?(?:my|the))?\s+(?P<kind>{_ITEMS})",
    rf"{_CANCEL}\s+(?:my|the)\s+(?P<kind>reminders|timers|alarms)",
)
def _cancel_all(match: re.Match[str]) -> Command:
    kind = match.group("kind").lower().rstrip("s")
    # "Reminders" means all of them (the list of reminders shows timers and alarms too).
    return Command("cancel_reminder", {"which": "all", "kind": "any" if kind == "reminder" else kind})


@_rule(
    rf"{_CANCEL}\s+(?:the\s+)?(?:reminder|timer|alarm)\s+(?:number\s+|no\.?\s+|#)?(?P<which>\d{{1,2}})",
    rf"{_CANCEL}\s+{_THE}(?P<kind>reminder|timer|alarm)(?:\s+(?:to|about|for|called|at|that)\s+(?P<which>.+))?",
    rf"{_CANCEL}\s+{_THE}(?P<which>.+?)\s+(?P<kind>reminder|timer|alarm)",
)
def _cancel(match: re.Match[str]) -> Command | None:
    groups = match.groupdict()
    kind = (groups.get("kind") or "any").lower()
    which = (groups.get("which") or "").strip()
    if not groups.get("kind"):
        return Command("cancel_reminder", {"which": which})  # a number from the list
    if len(which.split()) > MAX_NAME_WORDS:
        return None
    return Command("cancel_reminder", {"which": which or kind, "kind": "any" if kind == "reminder" else kind})


@_rule(
    r"(?:set|start|put\s+on|make|create)\s+(?:(?:a|an|the|my)\s+)?timer\s+(?:for|of)\s+(?P<d>.+?)"
    r"(?:\s+(?:for|called|named)\s+(?P<label>.+))?",
    r"(?:set|start|put\s+on|make|create)\s+(?:a|an|the|my)\s+(?P<d>.+?)\s+timer(?:\s+(?:for|called|named)\s+(?P<label>.+))?",
    r"timer\s+(?:for\s+)?(?P<d>.+)",
    r"(?P<d>.+?)\s+timer",
)
def _timer(match: re.Match[str]) -> Command | None:
    duration = re.sub(r"^(?:a|an)\s+(?=\d)", "", match.group("d").strip(), flags=re.IGNORECASE)
    if parse_duration(duration) is None:
        return None
    arguments: dict[str, Any] = {"duration": duration}
    label = (match.groupdict().get("label") or "").strip()
    if label:
        arguments["label"] = label
    return Command("set_timer", arguments)


@_rule(
    r"(?:set|make|create|put)\s+(?:(?:an?|the|my)\s+)?alarm\s+(?:for|at|to)\s+(?P<t>.+?)"
    r"(?:\s+(?:for|called|to)\s+(?P<label>.+))?",
    r"(?:set|make|create)\s+(?:(?:an?|the|my)\s+)?(?P<t>.+?)\s+alarm",
    r"wake\s+me(?:\s+up)?\s+(?:at\s+|by\s+)?(?P<t>.+)",
    r"alarm\s+(?:for|at)\s+(?P<t>.+)",
)
def _alarm(match: re.Match[str]) -> Command | None:
    time = match.group("t").strip()
    try:
        if parse_clock(time, now()) is None and not _is_time(time):
            return None
    except TimeError as exc:
        if not exc.understood:
            return None
    arguments: dict[str, Any] = {"time": time}
    label = (match.groupdict().get("label") or "").strip()
    if label:
        arguments["label"] = label
    return Command("set_alarm", arguments)


# -- volume ----------------------------------------------------------------------------------

_SOUND = r"(?:volume|sound|audio)"


@_rule(
    rf"(?:set|change|put|turn|make)\s+{_ARTICLE}{_SOUND}(?:\s+level)?\s+(?:to|at|up\s+to|down\s+to)\s+{_NUMBER}",
    rf"{_SOUND}(?:\s+level)?\s+(?:to\s+|at\s+)?{_NUMBER}",
)
def _set_volume(match: re.Match[str]) -> Command | None:
    level = number(match.group("n"))
    return None if level is None else Command("volume", {"action": "set", "percent": level})


_BY = r"(?:\s+by\s+(?:about\s+)?(?P<n>\d{1,3}|[a-z]+(?:[\s-][a-z]+)?)\s*(?:%|percent|per\s*cent)?)?"
_A_BIT = r"(?:\s+(?:a\s+bit|a\s+little|a\s+lot|some))?"


@_rule(
    rf"{_SOUND}\s+up{_BY}",
    rf"(?:turn|crank|pump)\s+(?:up\s+{_ARTICLE}(?:{_SOUND}|music)|{_ARTICLE}(?:{_SOUND}|it|music)\s+up){_A_BIT}{_BY}",
    rf"(?:increase|raise)\s+{_ARTICLE}{_SOUND}{_BY}",
    r"(?:make\s+it\s+)?louder",
)
def _volume_up(match: re.Match[str]) -> Command:
    return _step("volume", "up", match)


@_rule(
    rf"{_SOUND}\s+down{_BY}",
    rf"turn\s+(?:down\s+{_ARTICLE}(?:{_SOUND}|music)|{_ARTICLE}(?:{_SOUND}|it|music)\s+down){_A_BIT}{_BY}",
    rf"(?:decrease|lower|reduce)\s+{_ARTICLE}{_SOUND}{_BY}",
    r"(?:make\s+it\s+)?(?:quieter|softer)",
)
def _volume_down(match: re.Match[str]) -> Command:
    return _step("volume", "down", match)


@_rule(rf"(?:mute|silence)(?:\s+{_ARTICLE}(?:{_SOUND}|speakers?|{_COMPUTER}))?", rf"turn\s+off\s+{_ARTICLE}{_SOUND}")
def _mute(match: re.Match[str]) -> Command:
    return Command("volume", {"action": "mute"})


@_rule(rf"unmute(?:\s+{_ARTICLE}(?:{_SOUND}|speakers?|{_COMPUTER}))?", rf"turn\s+on\s+{_ARTICLE}{_SOUND}")
def _unmute(match: re.Match[str]) -> Command:
    return Command("volume", {"action": "unmute"})


# -- media -------------------------------------------------------------------------------------

_TRACK = r"(?:song|track|video|tune)"


@_rule(
    rf"(?:play|pause|resume|unpause)(?:\s+{_ARTICLE}(?:music|{_TRACK}|media|playback|it))?",
    r"play\s*/\s*pause",
)
def _play_pause(match: re.Match[str]) -> Command:
    return Command("media_control", {"action": "play_pause"})


@_rule(rf"stop\s+{_ARTICLE}(?:music|{_TRACK}|playback|media)")
def _stop(match: re.Match[str]) -> Command:
    return Command("media_control", {"action": "stop"})


@_rule(
    rf"(?:play\s+{_ARTICLE}|go\s+to\s+{_ARTICLE})?next\s+{_TRACK}",
    rf"skip(?:\s+(?:this|the))?\s+{_TRACK}",
    r"skip\s+(?:it|this)",
)
def _next(match: re.Match[str]) -> Command:
    return Command("media_control", {"action": "next"})


@_rule(
    rf"(?:play\s+{_ARTICLE}|go\s+to\s+{_ARTICLE})?(?:previous|prev|last)\s+{_TRACK}",
    rf"go\s+back\s+(?:a|one)\s+{_TRACK}",
)
def _previous(match: re.Match[str]) -> Command:
    return Command("media_control", {"action": "previous"})


# -- brightness ----------------------------------------------------------------------------------

_BRIGHTNESS = r"(?:(?:screen|display)\s+)?brightness"


@_rule(
    rf"(?:set|change|put|turn|make)\s+{_ARTICLE}{_BRIGHTNESS}(?:\s+level)?\s+(?:to|at|up\s+to|down\s+to)\s+{_NUMBER}",
    rf"{_BRIGHTNESS}(?:\s+level)?\s+(?:to\s+|at\s+)?{_NUMBER}",
)
def _set_brightness(match: re.Match[str]) -> Command | None:
    level = number(match.group("n"))
    return None if level is None else Command("brightness", {"action": "set", "percent": level})


@_rule(
    rf"{_BRIGHTNESS}\s+up{_BY}",
    rf"(?:turn\s+up|increase|raise)\s+{_ARTICLE}{_BRIGHTNESS}{_BY}",
    rf"turn\s+{_ARTICLE}{_BRIGHTNESS}\s+up{_A_BIT}{_BY}",
    rf"(?:make\s+{_ARTICLE}(?:screen|display)\s+)?brighter",
)
def _brightness_up(match: re.Match[str]) -> Command:
    return _step("brightness", "up", match)


@_rule(
    rf"{_BRIGHTNESS}\s+down{_BY}",
    rf"(?:turn\s+down|decrease|lower|reduce)\s+{_ARTICLE}{_BRIGHTNESS}{_BY}",
    rf"turn\s+{_ARTICLE}{_BRIGHTNESS}\s+down{_A_BIT}{_BY}",
    rf"dim\s+{_ARTICLE}(?:screen|display)",
    rf"(?:make\s+{_ARTICLE}(?:screen|display)\s+)?(?:dimmer|darker)",
)
def _brightness_down(match: re.Match[str]) -> Command:
    return _step("brightness", "down", match)


# -- screenshots and the battery --------------------------------------------------------------------


@_rule(
    r"(?:take|grab|capture|make|snap|get)\s+(?:a\s+|an\s+)?(?:screenshot|screen\s*shot|screen\s+capture|screen\s*grab)"
    r"(?:\s+of\s+(?:the\s+|my\s+)?(?:screen|desktop))?",
    r"(?:screenshot|screen\s*shot)",
    r"(?:capture|screenshot)\s+(?:the\s+|my\s+)?(?:screen|desktop)",
)
def _screenshot(match: re.Match[str]) -> Command:
    return Command("take_screenshot")


@_rule(
    r"battery(?:\s+(?:level|status|percentage|percent|life|charge|left))?",
    r"(?:what(?:'s|\s+is)|how(?:'s|\s+is)|check|show(?:\s+me)?|tell\s+me)\s+(?:the\s+|my\s+)?battery"
    r"(?:\s+(?:level|status|percentage|percent|life|charge|at))?",
    r"how\s+much\s+(?:battery|charge)\s+(?:do\s+i\s+have|have\s+i\s+got|is\s+left|is\s+there)(?:\s+left)?",
    rf"is\s+{_ARTICLE}(?:{_COMPUTER}|battery)\s+charging",
)
def _battery(match: re.Match[str]) -> Command:
    return Command("battery_status")


# -- lock, shut down, restart, sign out -------------------------------------------------------------------


@_rule(rf"lock(?:\s+{_ARTICLE}(?:{_COMPUTER}|screen))?(?:\s+up)?")
def _lock(match: re.Match[str]) -> Command:
    return Command("power", {"action": "lock"})


@_rule(
    rf"(?:shut\s*down|power\s+(?:off|down)|switch\s+off|turn\s+off)\s+{_ARTICLE}{_COMPUTER}",
    rf"shut\s*down(?:\s+{_ARTICLE}{_COMPUTER})?",
    rf"shut\s+{_ARTICLE}{_COMPUTER}\s+down",
)
def _shut_down(match: re.Match[str]) -> Command:
    return Command("power", {"action": "shutdown"})


@_rule(rf"(?:restart|reboot)(?:\s+{_ARTICLE}{_COMPUTER})?")
def _restart(match: re.Match[str]) -> Command:
    return Command("power", {"action": "restart"})


@_rule(r"(?:sign|log)\s*(?:me\s+)?(?:out|off)(?:\s+of\s+(?:windows|my\s+account|the\s+computer))?")
def _sign_out(match: re.Match[str]) -> Command:
    return Command("power", {"action": "sign_out"})


# -- open and close ---------------------------------------------------------------------------------------


@_rule(r"(?:open|launch)(?:\s+up)?\s+(?P<x>.+)")
def _open(match: re.Match[str]) -> Command | None:
    target = _name(match.group("x"))
    if target is None:
        return None
    if looks_like_address(target):
        return Command("open_website", {"site": target})
    lowered = target.lower()
    if re.search(r"\s(?:folder|directory)$", lowered) or looks_like_path(target) or folder_key(lowered):
        return Command("open_folder", {"folder": target})
    if re.search(r"\s(?:website|web\s+site|site|home\s*page)$", lowered) or site_key(lowered):
        return Command("open_website", {"site": target})
    return Command("open_app", {"name": target})


@_rule(r"(?:close|quit|exit)\s+(?P<x>.+)")
def _close(match: re.Match[str]) -> Command | None:
    target = _name(match.group("x"))
    return None if target is None else Command("close_app", {"name": target})


# -- helpers --------------------------------------------------------------------------------------------------


def route(text: str) -> Command | None:
    """The skill to run for a plain command, or None to let the model answer."""
    command = strip_politeness(text)
    if not command:
        return None
    for pattern, handler in _RULES:
        match = pattern.match(command)
        if match:
            found = handler(match)
            if found is not None:
                return found
    return None


def strip_politeness(text: str) -> str:
    """The command itself: "Hey Neon, could you open Notepad for me, please?" -> "open Notepad"."""
    command = " ".join(text.replace("’", "'").split())
    command = command.strip().rstrip(".!?").strip()
    for _ in range(2):
        command = _POLITE_END.sub("", _POLITE_START.sub("", command, count=1)).strip(" ,").rstrip(".!?").strip()
    return command


def number(text: str) -> int | None:
    """A percentage from digits or words ("40", "forty", "forty-five", "max"), or None."""
    text = re.sub(r"\s*(?:%|percent|per\s*cent)$", "", text.strip().lower())
    if text.isdigit():
        value = int(text)
        return value if 0 <= value <= 100 else None
    if text in _NUMBER_WORDS:
        return _NUMBER_WORDS[text]
    parts = re.split(r"[\s-]+", text)
    if len(parts) == 2 and parts[0] in _NUMBER_WORDS and parts[1] in _NUMBER_WORDS:
        tens, ones = _NUMBER_WORDS[parts[0]], _NUMBER_WORDS[parts[1]]
        if tens in (20, 30, 40, 50, 60, 70, 80, 90) and 1 <= ones <= 9:
            return tens + ones
    return None


def _step(skill: str, action: str, match: re.Match[str]) -> Command:
    arguments: dict[str, Any] = {"action": action}
    amount = match.groupdict().get("n")
    if amount:
        value = number(amount)
        if value:
            arguments["percent"] = value
    return Command(skill, arguments)


def _name(text: str) -> str | None:
    """The app, folder or site in "open X", or None when X looks like part of a sentence."""
    name = text.strip().strip("\"'").strip()
    if not name or len(name.split()) > MAX_NAME_WORDS:
        return None
    if looks_like_path(name) or looks_like_address(name):
        return name
    if "?" in name or _NOT_A_NAME.search(name):
        return None
    return name
