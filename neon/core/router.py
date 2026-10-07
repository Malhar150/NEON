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
