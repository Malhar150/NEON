"""Instant answers for distances, conversions and facts; the model uses the same tools instead of guessing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neon.config import Settings
from neon.core import Agent, build_agent
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT, VOICE_PROMPT_ADDITION
from neon.core.router import Command, route
from neon.llm import LLMError, MockProvider, ToolCall
from neon.skills import SkillRegistry, _http, weather
from neon.skills import currency as currency_skill
from neon.skills import distance as distance_skill
from neon.skills import wikipedia as wikipedia_skill

ROUTED: list[tuple[str, Command]] = [
    # distances
    ("distance between Mumbai and Pune", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("What's the distance between Paris and London?",
     Command("get_distance", {"origin": "Paris", "destination": "London"})),
    ("what is the road distance from Delhi to Agra", Command("get_distance", {"origin": "Delhi", "destination": "Agra"})),
    ("how far is Pune from Mumbai", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how far is Pune from Mumbai by road", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how far is it from Delhi to Agra in miles",
     Command("get_distance", {"origin": "Delhi", "destination": "Agra", "unit": "miles"})),
    ("how far from Mumbai to Goa", Command("get_distance", {"origin": "Mumbai", "destination": "Goa"})),
    ("Hey Neon, how long does it take to drive from Mumbai to Pune?",
     Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how long to drive from Mumbai to Pune", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how long is the drive from Pune to Goa", Command("get_distance", {"origin": "Pune", "destination": "Goa"})),
    ("how many km from Mumbai to Pune", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how many miles between New York and Boston",
     Command("get_distance", {"origin": "New York", "destination": "Boston", "unit": "miles"})),
    ("Mumbai to Pune distance", Command("get_distance", {"origin": "Mumbai", "destination": "Pune"})),
    ("how far is Pune from here", Command("get_distance", {"origin": "here", "destination": "Pune"})),
    # units (offline)
    ("convert 5 km to miles", Command("convert_units", {"value": 5.0, "from_unit": "km", "to_unit": "miles"})),
    ("100 fahrenheit in celsius",
     Command("convert_units", {"value": 100.0, "from_unit": "fahrenheit", "to_unit": "celsius"})),
    ("100°F in °C", Command("convert_units", {"value": 100.0, "from_unit": "°F", "to_unit": "°C"})),
    ("how many grams in a pound", Command("convert_units", {"value": 1.0, "from_unit": "pound", "to_unit": "grams"})),
    ("how many feet are in a mile", Command("convert_units", {"value": 1.0, "from_unit": "mile", "to_unit": "feet"})),
    ("how many ml in 2 cups", Command("convert_units", {"value": 2.0, "from_unit": "cups", "to_unit": "ml"})),
    ("5km to miles", Command("convert_units", {"value": 5.0, "from_unit": "km", "to_unit": "miles"})),
    ("what is 10 kg in pounds", Command("convert_units", {"value": 10.0, "from_unit": "kg", "to_unit": "pounds"})),
    ("how much is 20 gb in mb", Command("convert_units", {"value": 20.0, "from_unit": "gb", "to_unit": "mb"})),
    ("2 hours in minutes", Command("convert_units", {"value": 2.0, "from_unit": "hours", "to_unit": "minutes"})),
    ("100 pounds to kg", Command("convert_units", {"value": 100.0, "from_unit": "pounds", "to_unit": "kg"})),
    ("60 mph to km/h", Command("convert_units", {"value": 60.0, "from_unit": "mph", "to_unit": "km/h"})),
    # money
    ("100 usd to inr", Command("convert_currency", {"amount": 100.0, "from_currency": "usd", "to_currency": "inr"})),
    ("convert 50 euros to rupees",
     Command("convert_currency", {"amount": 50.0, "from_currency": "euros", "to_currency": "rupees"})),
    ("$100 to inr", Command("convert_currency", {"amount": 100.0, "from_currency": "$", "to_currency": "inr"})),
    ("usd to inr", Command("convert_currency", {"amount": 1.0, "from_currency": "usd", "to_currency": "inr"})),
    ("what is the dollar to rupee rate",
     Command("convert_currency", {"amount": 1.0, "from_currency": "dollar", "to_currency": "rupee"})),
    ("how many rupees is 100 dollars",
     Command("convert_currency", {"amount": 100.0, "from_currency": "dollars", "to_currency": "rupees"})),
    ("100 pounds to rupees",
     Command("convert_currency", {"amount": 100.0, "from_currency": "pounds", "to_currency": "rupees"})),
    ("1.5 lakh rupees to dollars",
     Command("convert_currency", {"amount": 150000.0, "from_currency": "rupees", "to_currency": "dollars"})),
    # facts from Wikipedia
    ("capital of France", Command("wikipedia", {"topic": "France", "detail": "capital"})),
    ("what's the capital of the united states", Command("wikipedia", {"topic": "united states", "detail": "capital"})),
    ("population of India", Command("wikipedia", {"topic": "India", "detail": "population"})),
    ("what is the population of Tokyo", Command("wikipedia", {"topic": "Tokyo", "detail": "population"})),
    ("how many people live in Mumbai", Command("wikipedia", {"topic": "Mumbai", "detail": "population"})),
    ("india's population", Command("wikipedia", {"topic": "india", "detail": "population"})),
    ("who is Narendra Modi", Command("wikipedia", {"topic": "Narendra Modi"}, explain=True)),
    ("Who was Albert Einstein?", Command("wikipedia", {"topic": "Albert Einstein"}, explain=True)),
    ("wikipedia black holes", Command("wikipedia", {"topic": "black holes"}, explain=True)),
    ("look up the eiffel tower on wikipedia", Command("wikipedia", {"topic": "the eiffel tower"}, explain=True)),
    ("search wikipedia for taj mahal", Command("wikipedia", {"topic": "taj mahal"}, explain=True)),
    ("what does wikipedia say about Pune", Command("wikipedia", {"topic": "Pune"}, explain=True)),
]  # fmt: skip

NOT_ROUTED = [
    # general questions and writing: the model answers these itself
    "explain photosynthesis",
    "what is photosynthesis",
    "write a birthday message for my mom",
    "tell me a joke",
    "how do I make tea",
    "what is 2 + 2",
    "what time is it",
    # not clear enough for an instant answer: the model decides (and can call the same tools)
    "how far is the moon from earth",
    "how far is the sun",
    "how far is Pune from Mumbai by train",
    "how long is the flight from Mumbai to Delhi",
    "distance between two points",
    "how far is it from me to you",
    "who is the president of usa",
    "who are you",
    "who is there",
    "who's better, messi or ronaldo",
    "who is your creator",
    "what's the population",
    "capital of my business",
    "5 minutes to 6",
    "convert this file to pdf",
    "love to code",
    "tell me about yourself",
]

#: Commands from earlier stages that must keep working exactly as before.
STILL_ROUTED: list[tuple[str, Command]] = [
    ("search google for python news", Command("search_in_browser", {"query": "python news", "site": "google"})),
    ("search youtube for cat videos", Command("search_in_browser", {"query": "cat videos", "site": "youtube"})),
    ("search the web for cricket scores", Command("web_search", {"query": "cricket scores"}, explain=True)),
    ("weather in Mumbai", Command("get_weather", {"day": "today", "place": "Mumbai"})),
    ("what's the weather tomorrow in Pune", Command("get_weather", {"day": "tomorrow", "place": "Pune"})),
    ("open youtube", Command("open_website", {"site": "youtube"})),
    ("open wikipedia", Command("open_website", {"site": "wikipedia"})),
    ("open google maps", Command("open_website", {"site": "google maps"})),
    ("open notepad", Command("open_app", {"name": "notepad"})),
    ("close chrome", Command("close_app", {"name": "chrome"})),
    ("remind me in 20 minutes to drink water",
     Command("set_reminder", {"text": "drink water", "when": "in 20 minutes"})),
    ("set a timer for 5 minutes", Command("set_timer", {"duration": "5 minutes"})),
    ("5 minute timer", Command("set_timer", {"duration": "5 minute"})),
    ("set an alarm for 7am", Command("set_alarm", {"time": "7am"})),
    ("what reminders do I have", Command("list_reminders")),
    ("volume up", Command("volume", {"action": "up"})),
    ("set volume to 40", Command("volume", {"action": "set", "percent": 40})),
    ("next song", Command("media_control", {"action": "next"})),
    ("brightness to 50", Command("brightness", {"action": "set", "percent": 50})),
    ("take a screenshot", Command("take_screenshot")),
    ("lock my laptop", Command("power", {"action": "lock"})),
]  # fmt: skip


@pytest.mark.parametrize(("text", "command"), ROUTED)
def test_routed(text: str, command: Command) -> None:
    assert route(text) == command


@pytest.mark.parametrize("text", NOT_ROUTED)
def test_not_routed(text: str) -> None:
    assert route(text) is None


@pytest.mark.parametrize(("text", "command"), STILL_ROUTED)
def test_earlier_commands_route_the_same(text: str, command: Command) -> None:
    assert route(text) == command


def test_every_routed_skill_exists(registry: SkillRegistry) -> None:
    for text, command in ROUTED:
        found = registry.get(command.skill)
        assert found is not None, text
        assert set(command.arguments) <= set(found.parameters["properties"]), text


# -- in the agent ---------------------------------------------------------------------------------

MUMBAI = {"name": "Mumbai", "latitude": 19.07283, "longitude": 72.88261, "country": "India", "admin1": "Maharashtra"}
PUNE = {"name": "Pune", "latitude": 18.51957, "longitude": 73.85535, "country": "India", "admin1": "Maharashtra"}


def agent_with(tmp_path: Path, script: list[Any] | None = None) -> tuple[Agent, MockProvider]:
    provider = MockProvider(script if script is not None else [])
    return build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider), provider


@pytest.fixture
def maps(monkeypatch: pytest.MonkeyPatch) -> None:
    def geocode(url: str, timeout: float = 10.0) -> Any:
        return {"results": [MUMBAI if "Mumbai" in url else PUNE]}

    monkeypatch.setattr(weather, "fetch_json", geocode)
    monkeypatch.setattr(
        _http, "get_json", lambda url, timeout=8.0: {"code": "Ok", "routes": [{"distance": 148230, "duration": 11130}]}
    )


def test_distance_is_instant(tmp_path: Path, maps: None) -> None:
    agent, provider = agent_with(tmp_path)  # an empty script: any call to the model would fail
    result = agent.chat("what's the distance between Mumbai and Pune?")
    assert result.routed and result.steps == 0
    assert result.reply.startswith(
        "From Mumbai (Maharashtra, India) to Pune (Maharashtra, India) it's about 119 km in a straight line. "
        "By road it's about 148 km"
    )
    assert provider.calls == []


@pytest.mark.parametrize(
    ("text", "reply"),
    [("how far is Pune from Mumbai", distance_skill.NO_INTERNET),
     ("100 usd to inr", currency_skill.NO_INTERNET),
     ("population of India", wikipedia_skill.NO_INTERNET)],
)  # fmt: skip
def test_without_internet_one_plain_sentence(tmp_path: Path, text: str, reply: str) -> None:
    agent, provider = agent_with(tmp_path)
    result = agent.chat(text)
    assert result.reply == reply
    assert "Error" not in result.reply and "Traceback" not in result.reply
    assert provider.calls == []


def test_units_work_offline_and_instantly(tmp_path: Path) -> None:
    agent, provider = agent_with(tmp_path)
    assert agent.chat("convert 5 km to miles").reply == "5 kilometres is 3.11 miles."
    assert agent.chat("how many grams in a pound").reply == "1 pound is 453.59 grams."
    assert provider.calls == []


def test_currency_is_instant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        _http, "get_json", lambda url, timeout=8.0: {"base": "USD", "date": "2026-10-07", "rates": {"INR": 88.1}}
    )
    agent, _ = agent_with(tmp_path)
    assert agent.chat("100 usd to inr").reply.startswith("100 US dollars is about 8,810 Indian rupees")


def test_who_is_answers_from_wikipedia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = {"type": "standard", "title": "Albert Einstein", "wikibase_item": "Q937",
               "extract": "Albert Einstein was a German-born theoretical physicist."}  # fmt: skip
    monkeypatch.setattr(_http, "get_json", lambda url, timeout=8.0: summary)
    agent, provider = agent_with(tmp_path, ["Albert Einstein was a German-born physicist (Wikipedia)."])
    result = agent.chat("who was Albert Einstein?")
    assert result.reply == "Albert Einstein was a German-born physicist (Wikipedia)."
    assert result.routed and result.steps == 1 and not result.corrected
    messages, _ = provider.calls[0]
    assert messages[-1]["role"] == "tool"
    assert messages[-1]["content"].startswith("From Wikipedia (Albert Einstein):")


def test_who_is_without_a_model_shows_the_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = {"type": "standard", "title": "Albert Einstein", "extract": "Albert Einstein was a physicist."}
    monkeypatch.setattr(_http, "get_json", lambda url, timeout=8.0: summary)
    agent, _ = agent_with(tmp_path, [LLMError("Can't reach Ollama.")])
    assert agent.chat("who was Albert Einstein").reply == "From Wikipedia (Albert Einstein): Albert Einstein was a physicist."


def test_facts_from_wikipedia_are_not_mistaken_for_actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = {"type": "standard", "title": "Howrah Bridge", "extract": "The Howrah Bridge opened in 1943."}
    monkeypatch.setattr(_http, "get_json", lambda url, timeout=8.0: summary)
    agent, _ = agent_with(
        tmp_path, [ToolCall("wikipedia", {"topic": "Howrah Bridge"}), "The Howrah Bridge has been opened since 1943."]
    )
    result = agent.chat("when did the howrah bridge open?")
    assert not result.corrected
    assert result.reply == "The Howrah Bridge has been opened since 1943."


def test_a_made_up_action_is_still_corrected(tmp_path: Path, maps: None) -> None:
    agent, _ = agent_with(tmp_path, [ToolCall("get_distance", {"origin": "Mumbai", "destination": "Pune"}),
                                     "I've opened Google Maps for you."])  # fmt: skip
    result = agent.chat("can you plan my trip to Pune")
    assert result.corrected
    assert "nothing was opened" in result.reply


def test_the_model_calls_the_distance_tool_itself(tmp_path: Path, maps: None) -> None:
    agent, provider = agent_with(
        tmp_path,
        [ToolCall("get_distance", {"origin": "Mumbai", "destination": "Pune"}), "It's about 148 km by road."],
    )
    result = agent.chat("is Pune close to Mumbai?")
    assert not result.routed
    assert result.reply == "It's about 148 km by road."
    assert [call.name for call in result.skill_calls] == ["get_distance"]
    _, tools = provider.calls[0]
    names = {tool["function"]["name"] for tool in tools}
    assert {"get_distance", "convert_units", "convert_currency", "wikipedia", "web_search"} <= names


def test_when_a_tool_fails_the_model_sees_why(tmp_path: Path) -> None:
    agent, provider = agent_with(
        tmp_path,
        [ToolCall("wikipedia", {"topic": "Pune", "detail": "population"}),
         "I couldn't check just now, but I think Pune has about 7 million people (a guess)."],
    )  # fmt: skip
    result = agent.chat("roughly how many folks are in Pune these days")
    assert result.reply.endswith("(a guess).")
    messages, _ = provider.calls[1]
    assert messages[-1] == {"role": "tool", "content": f"Error: {wikipedia_skill.NO_INTERNET}", "tool_name": "wikipedia"}


@pytest.mark.parametrize(
    ("text", "answer"),
    [("explain photosynthesis", "Plants use sunlight, water and carbon dioxide to make sugar and oxygen."),
     ("write a birthday message for my mom", "Happy birthday, Mom! Thank you for everything you do. I love you!")],
)  # fmt: skip
def test_general_questions_get_a_normal_model_answer(tmp_path: Path, text: str, answer: str) -> None:
    agent, provider = agent_with(tmp_path, [answer])
    result = agent.chat(text)
    assert result.ok and not result.routed and not result.corrected
    assert result.reply == answer
    assert result.skill_calls == [] and result.steps == 1
    messages, _ = provider.calls[0]
    assert messages[0] == {"role": "system", "content": DEFAULT_SYSTEM_PROMPT}


def test_the_prompt_says_to_use_tools_for_facts() -> None:
    prompt = DEFAULT_SYSTEM_PROMPT
    for name in ("get_distance", "convert_units", "convert_currency", "wikipedia", "web_search"):
        assert name in prompt
    assert "Get facts from the tools, not from memory." in prompt
    assert "general explanations" in prompt and "writing" in prompt
    assert "clearly marked as a guess" in prompt
    assert "Never state a made-up number or fact as true." in prompt
    assert "Be honest about what you did." in prompt  # the honesty rule stays


def test_voice_mode_keeps_replies_short(tmp_path: Path) -> None:
    provider = MockProvider(["Hi."])
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider, voice=True)
    assert agent.system_prompt.endswith(VOICE_PROMPT_ADDITION)
    assert "one to three sentences" in agent.system_prompt


@pytest.mark.parametrize("message", [distance_skill.NO_INTERNET, currency_skill.NO_INTERNET, wikipedia_skill.NO_INTERNET])
def test_no_internet_is_one_plain_sentence(message: str) -> None:
    assert message.count(".") == 1 and message.endswith(".")
    assert "internet" in message


def test_the_offline_mock_names_the_new_abilities(tmp_path: Path) -> None:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"))
    reply = agent.chat("hello").reply
    for example in ("distance between Mumbai and Pune", "convert 5 km to miles", "100 usd to inr", "capital of France"):
        assert example in reply
