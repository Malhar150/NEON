"""The instant commands for weather, web search, reminders, timers and alarms, alone and in the agent."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from neon.config import Settings
from neon.core import Agent, build_agent
from neon.core.honesty import CANT_DO_THAT
from neon.core.router import Command, route
from neon.llm import LLMError, MockProvider, ToolCall
from neon.skills import SkillRegistry
from neon.skills import reminders as reminder_skills
from neon.skills import weather as weather_skill
from neon.skills import web_search as web_search_skill

ROUTED: list[tuple[str, Command]] = [
    # the weather
    ("weather in Mumbai", Command("get_weather", {"day": "today", "place": "Mumbai"})),
    ("What's the weather in Mumbai?", Command("get_weather", {"day": "today", "place": "Mumbai"})),
    ("what's the weather tomorrow in Pune", Command("get_weather", {"day": "tomorrow", "place": "Pune"})),
    ("what's the weather like in Pune today", Command("get_weather", {"day": "today", "place": "Pune"})),
    ("what will the weather be like tomorrow", Command("get_weather", {"day": "tomorrow"})),
    ("weather in New York tomorrow", Command("get_weather", {"day": "tomorrow", "place": "New York"})),
    ("weather forecast for tomorrow", Command("get_weather", {"day": "tomorrow"})),
    ("how's the weather", Command("get_weather", {"day": "today"})),
    ("weather", Command("get_weather", {"day": "today"})),
    ("temperature in Delhi", Command("get_weather", {"day": "today", "place": "Delhi"})),
    ("Pune weather", Command("get_weather", {"day": "today", "place": "Pune"})),
    ("mumbai weather tomorrow", Command("get_weather", {"day": "tomorrow", "place": "mumbai"})),
    ("tomorrow's weather in Pune", Command("get_weather", {"day": "tomorrow", "place": "Pune"})),
    ("will it rain tomorrow in Pune", Command("get_weather", {"day": "tomorrow", "place": "Pune"})),
    ("is it going to rain today", Command("get_weather", {"day": "today"})),
    # the web (the model answers from the results)
    ("search the web for python 3.14 release date",
     Command("web_search", {"query": "python 3.14 release date"}, explain=True)),
    ("search the internet for cricket scores", Command("web_search", {"query": "cricket scores"}, explain=True)),
    ("search online for cheap flights to Goa", Command("web_search", {"query": "cheap flights to Goa"}, explain=True)),
    ("look up IPL score online", Command("web_search", {"query": "IPL score"}, explain=True)),
    ("look up the weather in Pune online", Command("web_search", {"query": "the weather in Pune"}, explain=True)),
    ("look Virat Kohli up online", Command("web_search", {"query": "Virat Kohli"}, explain=True)),
    ("find the best pizza near Baner on the internet",
     Command("web_search", {"query": "the best pizza near Baner"}, explain=True)),
    ("search the web for weather in Pune", Command("web_search", {"query": "weather in Pune"}, explain=True)),
    # the browser still opens for Google and YouTube
    ("search google for python news", Command("search_in_browser", {"query": "python news", "site": "google"})),
    ("look up the weather in Pune on google",
     Command("search_in_browser", {"query": "the weather in Pune", "site": "google"})),
    ("google the weather in Pune", Command("search_in_browser", {"query": "the weather in Pune", "site": "google"})),
    ("search youtube for cat videos", Command("search_in_browser", {"query": "cat videos", "site": "youtube"})),
    # reminders
    ("remind me in 20 minutes to drink water",
     Command("set_reminder", {"text": "drink water", "when": "in 20 minutes"})),
    ("Remind me in twenty minutes to drink water, please",
     Command("set_reminder", {"text": "drink water", "when": "in twenty minutes"})),
    ("remind me at 6pm to call mom", Command("set_reminder", {"text": "call mom", "when": "at 6pm"})),
    ("remind me to call mom at 6pm", Command("set_reminder", {"text": "call mom", "when": "at 6pm"})),
    ("remind me to drink water in 20 minutes",
     Command("set_reminder", {"text": "drink water", "when": "in 20 minutes"})),
    ("remind me to look at the stars in five minutes",
     Command("set_reminder", {"text": "look at the stars", "when": "in five minutes"})),
    ("remind me tomorrow at 9am to pay the rent",
     Command("set_reminder", {"text": "pay the rent", "when": "tomorrow at 9am"})),
    ("remind me about the meeting at 3", Command("set_reminder", {"text": "the meeting", "when": "at 3"})),
    ("remind me in 20 minutes", Command("set_reminder", {"text": "", "when": "in 20 minutes"})),
    # timers
    ("set a timer for 5 minutes", Command("set_timer", {"duration": "5 minutes"})),
    ("set a timer for five minutes", Command("set_timer", {"duration": "five minutes"})),
    ("set a timer for ten minutes for the pasta",
     Command("set_timer", {"duration": "ten minutes", "label": "the pasta"})),
    ("start a 10-minute timer", Command("set_timer", {"duration": "10-minute"})),
    ("set a 5 minute timer", Command("set_timer", {"duration": "5 minute"})),
    ("timer for 3 minutes", Command("set_timer", {"duration": "3 minutes"})),
    ("an hour and a half timer", Command("set_timer", {"duration": "an hour and a half"})),
    # alarms
    ("set an alarm for 7am", Command("set_alarm", {"time": "7am"})),
    ("set an alarm for 6:30 tomorrow", Command("set_alarm", {"time": "6:30 tomorrow"})),
    ("set an alarm for 7am to go running", Command("set_alarm", {"time": "7am", "label": "go running"})),
    ("set a 7am alarm", Command("set_alarm", {"time": "7am"})),
    ("wake me up at 7", Command("set_alarm", {"time": "7"})),
    ("wake me up in 20 minutes", Command("set_alarm", {"time": "in 20 minutes"})),
    # listing
    ("list my reminders", Command("list_reminders")),
    ("what reminders do I have", Command("list_reminders")),
    ("What reminders do I have?", Command("list_reminders")),
    ("what are my reminders", Command("list_reminders")),
    ("show my timers and alarms", Command("list_reminders")),
    ("do I have any alarms set", Command("list_reminders")),
    ("my reminders", Command("list_reminders")),
    # cancelling
    ("cancel the water reminder", Command("cancel_reminder", {"which": "water", "kind": "any"})),
    ("cancel the reminder to drink water", Command("cancel_reminder", {"which": "drink water", "kind": "any"})),
    ("cancel the timer", Command("cancel_reminder", {"which": "timer", "kind": "timer"})),
    ("stop the alarm", Command("cancel_reminder", {"which": "alarm", "kind": "alarm"})),
    ("cancel the 7am alarm", Command("cancel_reminder", {"which": "7am", "kind": "alarm"})),
    ("cancel reminder number 2", Command("cancel_reminder", {"which": "2"})),
    ("cancel all reminders", Command("cancel_reminder", {"which": "all", "kind": "any"})),
    ("cancel all my reminders", Command("cancel_reminder", {"which": "all", "kind": "any"})),
    ("clear my reminders", Command("cancel_reminder", {"which": "all", "kind": "any"})),
    ("delete all my alarms", Command("cancel_reminder", {"which": "all", "kind": "alarm"})),
]  # fmt: skip

NOT_ROUTED = [
    "what is the temperature of the sun",
    "I love rainy weather",
    "the weather is nice today",
    "how does weather forecasting work",
    "remind me later",
    "remind me",
    "set a timer",
    "set an alarm",
    "what is a timer",
    "cancel my subscription",
    "search for python news",  # no "web" or "online": the model decides
    "how does web search work",
    "is the internet down",
]


@pytest.mark.parametrize(("text", "command"), ROUTED)
def test_routed(text: str, command: Command) -> None:
    assert route(text) == command


@pytest.mark.parametrize("text", NOT_ROUTED)
def test_not_routed(text: str) -> None:
    assert route(text) is None


def test_pc_commands_are_not_taken(fake_pc: Any) -> None:
    assert route("open weather") == Command("open_app", {"name": "weather"})
    assert route("open the alarms app") == Command("open_app", {"name": "the alarms app"})
    assert route("stop the music") == Command("media_control", {"action": "stop"})
    assert route("turn off the sound") == Command("volume", {"action": "mute"})


def test_every_routed_skill_exists(registry: SkillRegistry) -> None:
    for text, command in ROUTED:
        found = registry.get(command.skill)
        assert found is not None, text
        assert set(command.arguments) <= set(found.parameters["properties"]), text


# -- in the agent ---------------------------------------------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 10, 4, 18, 30, tzinfo=IST)
RESULTS = [
    {"title": "Python 3.14.0", "href": "https://www.python.org/downloads/release/python-3140/",
     "body": "Python 3.14.0 was released on 7 October 2025."},
]  # fmt: skip


def agent_with(tmp_path: Path, script: list[Any] | None = None) -> tuple[Agent, MockProvider]:
    provider = MockProvider(script if script is not None else [])
    return build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider), provider


@pytest.fixture
def search_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_search_skill, "run_search", lambda query, max_results=5: list(RESULTS))


def test_weather_is_instant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def open_meteo(url: str, timeout: float = 10.0) -> Any:
        if url.startswith(weather_skill.GEOCODING_URL):
            return {"results": [{"name": "Mumbai", "latitude": 19.07, "longitude": 72.88, "country": "India"}]}
        return {
            "current": {"temperature_2m": 29, "weather_code": 1},
            "daily": {"weather_code": [1, 1], "temperature_2m_max": [31, 31], "temperature_2m_min": [26, 25]},
        }

    monkeypatch.setattr(weather_skill, "fetch_json", open_meteo)
    agent, provider = agent_with(tmp_path)  # an empty script: any call to the model would fail
    result = agent.chat("what's the weather in Mumbai?")
    assert result.routed and result.steps == 0
    assert result.reply == (
        "Right now in Mumbai, India it's 29°C and mostly clear. Today: mostly clear, 26 to 31°C. (From Open-Meteo.)"
    )
    assert provider.calls == []


def test_weather_without_internet_says_so(tmp_path: Path) -> None:
    agent, _ = agent_with(tmp_path)
    assert agent.chat("weather in Pune").reply == weather_skill.NO_INTERNET


def test_web_search_then_the_model_answers_from_the_results(tmp_path: Path, search_results: None) -> None:
    answer = "<think>Look at result 1.</think>Python 3.14 came out on 7 October 2025 (python.org)."
    agent, provider = agent_with(tmp_path, [answer])
    result = agent.chat("search the web for python 3.14 release date")
    assert result.reply == "Python 3.14 came out on 7 October 2025 (python.org)."
    assert result.routed and result.steps == 1 and not result.corrected
    assert [call.name for call in result.skill_calls] == ["web_search"]
    messages, tools = provider.calls[0]
    assert "web_search" in {tool["function"]["name"] for tool in tools}
    assert messages[-1]["role"] == "tool"
    assert "Source: https://www.python.org/downloads/release/python-3140/" in messages[-1]["content"]
    assert agent.memory.messages[-1] == {"role": "assistant", "content": result.reply}


def test_web_search_without_a_model_shows_the_results(tmp_path: Path, search_results: None) -> None:
    agent, _ = agent_with(tmp_path, [LLMError("Can't reach Ollama.")])
    result = agent.chat("look up python 3.14 online")
    assert result.reply.startswith('Web results for "python 3.14":\n1. Python 3.14.0')
    assert result.steps == 0


def test_if_the_model_asks_for_another_skill_the_results_are_shown(tmp_path: Path, search_results: None) -> None:
    agent, provider = agent_with(tmp_path, [ToolCall("web_search", {"query": "python 3.14 again"})])
    result = agent.chat("search the web for python 3.14")
    assert result.reply.startswith('Web results for "python 3.14":')
    assert [call.name for call in result.skill_calls] == ["web_search"]  # it did not search twice


def test_web_search_with_the_offline_mock_provider(tmp_path: Path, search_results: None) -> None:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"))
    assert agent.chat("search the web for python 3.14").reply.startswith('Web results for "python 3.14"')


def test_web_search_without_internet_does_not_ask_the_model(tmp_path: Path) -> None:
    agent, provider = agent_with(tmp_path)
    assert agent.chat("search the web for python news").reply == web_search_skill.NO_INTERNET
    assert provider.calls == []


def test_an_answer_that_claims_an_action_is_still_corrected(tmp_path: Path, search_results: None) -> None:
    agent, _ = agent_with(tmp_path, ["I've opened python.org for you."])
    result = agent.chat("search the web for python 3.14")
    assert result.corrected
    assert result.reply == CANT_DO_THAT


def test_news_from_the_web_is_not_mistaken_for_an_action(tmp_path: Path, search_results: None) -> None:
    agent, _ = agent_with(tmp_path, ["The new Mumbai metro line has been opened."])
    result = agent.chat("search the web for mumbai metro news")
    assert not result.corrected
    assert result.reply == "The new Mumbai metro line has been opened."


def test_the_model_may_search_by_itself(tmp_path: Path, search_results: None) -> None:
    agent, _ = agent_with(
        tmp_path,
        [ToolCall("web_search", {"query": "python 3.14 release"}), "It came out on 7 October 2025, says python.org."],
    )
    result = agent.chat("when did python 3.14 come out?")
    assert not result.routed
    assert result.reply == "It came out on 7 October 2025, says python.org."


def test_reminders_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reminder_skills, "now", lambda: NOW)
    agent, provider = agent_with(tmp_path)
    reply = agent.chat("remind me in 20 minutes to drink water").reply
    assert reply == "OK, I'll remind you at 6:50 PM (in 20 minutes): drink water. It only goes off while Neon is open."
    assert agent.chat("set a timer for 5 minutes").reply.startswith("Timer set for 5 minutes.")
    assert agent.chat("what reminders do I have").reply.startswith("You have 2 reminders:")
    assert agent.chat("cancel the water reminder").reply == "Cancelled the reminder: drink water."
    agent.skills.context.ask = lambda question: question == "Cancel your only one (timer for 5 minutes)?"
    assert agent.chat("cancel all reminders").reply == "Cancelled the timer for 5 minutes."
    assert provider.calls == []  # all without the model
    saved = json.loads((tmp_path / "data" / "reminders.json").read_text(encoding="utf-8"))
    assert saved["reminders"] == []


def test_a_reminder_the_model_only_claims_is_corrected(tmp_path: Path) -> None:
    agent, _ = agent_with(tmp_path, ["Sure! I've set a reminder for 6pm to call mom."])
    result = agent.chat("can you make sure I call mom later")
    assert result.corrected
    assert result.reply == CANT_DO_THAT
    assert not (tmp_path / "data" / "reminders.json").exists()


def test_a_failed_reminder_is_reported_not_claimed(tmp_path: Path) -> None:
    agent, _ = agent_with(
        tmp_path, [ToolCall("set_reminder", {"text": "call mom", "when": "sometime"}), "Done, I'll remind you!"]
    )
    result = agent.chat("remind me to call mom sometime")
    assert result.corrected
    assert result.reply.startswith("Sorry, that didn't work: I couldn't understand the time \"sometime\".")
