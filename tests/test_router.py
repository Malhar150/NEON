"""The fast path: plain PC commands run at once, without the model; everything else goes to the model."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from neon.config import Settings
from neon.core import Agent, build_agent
from neon.core.router import Command, number, route, strip_politeness
from neon.llm import LLMError, MockProvider, ToolCall
from neon.memory import ConversationMemory
from neon.pc.mock import FakeWindows
from neon.pc.system import NOT_WINDOWS
from neon.skills import SkillRegistry

COMMANDS: list[tuple[str, str, dict[str, Any]]] = [
    # open and close
    ("open notepad", "open_app", {"name": "notepad"}),
    ("Open File Explorer.", "open_app", {"name": "File Explorer"}),
    ("launch chrome", "open_app", {"name": "chrome"}),
    ("open up spotify", "open_app", {"name": "spotify"}),
    ("Can you open Notepad for me, please?", "open_app", {"name": "Notepad"}),
    ("Hey Neon, open the calculator", "open_app", {"name": "the calculator"}),
    ("close notepad", "close_app", {"name": "notepad"}),
    ("quit chrome", "close_app", {"name": "chrome"}),
    ("please close Microsoft Word", "close_app", {"name": "Microsoft Word"}),
    # folders and websites
    ("open downloads", "open_folder", {"folder": "downloads"}),
    ("open my documents folder", "open_folder", {"folder": "my documents folder"}),
    ("open the desktop", "open_folder", {"folder": "the desktop"}),
    ("open the projects folder", "open_folder", {"folder": "the projects folder"}),
    ("open C:\\Users\\malhar\\Projects", "open_folder", {"folder": "C:\\Users\\malhar\\Projects"}),
    ("open youtube", "open_website", {"site": "youtube"}),
    ("open gmail", "open_website", {"site": "gmail"}),
    ("open bbc.co.uk", "open_website", {"site": "bbc.co.uk"}),
    ("open https://example.com/a?b=1", "open_website", {"site": "https://example.com/a?b=1"}),
    ("open the BBC website", "open_website", {"site": "the BBC website"}),
    ("open youtube dot com", "open_website", {"site": "youtube dot com"}),
    ("google maps", "open_website", {"site": "google maps"}),
    # searches
    ("play lofi beats on youtube", "search_in_browser", {"query": "lofi beats", "site": "youtube"}),
    ("Play Shape of You on YouTube.", "search_in_browser", {"query": "Shape of You", "site": "youtube"}),
    ("search youtube for cat videos", "search_in_browser", {"query": "cat videos", "site": "youtube"}),
    ("search google for python news", "search_in_browser", {"query": "python news", "site": "google"}),
    ("look up the weather in Pune on google", "search_in_browser", {"query": "the weather in Pune", "site": "google"}),
    ("google best biryani near me", "search_in_browser", {"query": "best biryani near me", "site": "google"}),
    # volume
    ("volume up", "volume", {"action": "up"}),
    ("Volume up by 20%", "volume", {"action": "up", "percent": 20}),
    ("turn the volume up", "volume", {"action": "up"}),
    ("turn it up a bit", "volume", {"action": "up"}),
    ("turn up the music", "volume", {"action": "up"}),
    ("increase the volume", "volume", {"action": "up"}),
    ("louder", "volume", {"action": "up"}),
    ("volume down", "volume", {"action": "down"}),
    ("turn the sound down by 30 percent", "volume", {"action": "down", "percent": 30}),
    ("quieter please", "volume", {"action": "down"}),
    ("set volume to 40", "volume", {"action": "set", "percent": 40}),
    ("set the volume to 40%", "volume", {"action": "set", "percent": 40}),
    ("Set the volume to forty percent.", "volume", {"action": "set", "percent": 40}),
    ("volume 65", "volume", {"action": "set", "percent": 65}),
    ("volume to max", "volume", {"action": "set", "percent": 100}),
    ("mute", "volume", {"action": "mute"}),
    ("mute the sound", "volume", {"action": "mute"}),
    ("unmute", "volume", {"action": "unmute"}),
    # media
    ("pause", "media_control", {"action": "play_pause"}),
    ("play", "media_control", {"action": "play_pause"}),
    ("pause the music", "media_control", {"action": "play_pause"}),
    ("resume", "media_control", {"action": "play_pause"}),
    ("next song", "media_control", {"action": "next"}),
    ("Next track.", "media_control", {"action": "next"}),
    ("skip this song", "media_control", {"action": "next"}),
    ("play the next song", "media_control", {"action": "next"}),
    ("previous song", "media_control", {"action": "previous"}),
    ("go back a track", "media_control", {"action": "previous"}),
    ("stop the music", "media_control", {"action": "stop"}),
    # brightness
    ("brightness 70", "brightness", {"action": "set", "percent": 70}),
    ("set brightness to 30%", "brightness", {"action": "set", "percent": 30}),
    ("set the screen brightness to fifty", "brightness", {"action": "set", "percent": 50}),
    ("brightness up", "brightness", {"action": "up"}),
    ("increase the brightness by 20", "brightness", {"action": "up", "percent": 20}),
    ("brighter", "brightness", {"action": "up"}),
    ("brightness down", "brightness", {"action": "down"}),
    ("dim the screen", "brightness", {"action": "down"}),
    # screenshots and the battery
    ("take a screenshot", "take_screenshot", {}),
    ("Screenshot.", "take_screenshot", {}),
    ("capture the screen", "take_screenshot", {}),
    ("battery", "battery_status", {}),
    ("battery level", "battery_status", {}),
    ("what's my battery at", "battery_status", {}),
    ("how much battery do I have left", "battery_status", {}),
    ("is my laptop charging?", "battery_status", {}),
    # lock, shut down, restart, sign out
    ("lock my laptop", "power", {"action": "lock"}),
    ("lock the computer", "power", {"action": "lock"}),
    ("lock", "power", {"action": "lock"}),
    ("shut down", "power", {"action": "shutdown"}),
    ("shut down my computer now", "power", {"action": "shutdown"}),
    ("turn off my pc", "power", {"action": "shutdown"}),
    ("restart", "power", {"action": "restart"}),
    ("reboot the laptop", "power", {"action": "restart"}),
    ("sign out", "power", {"action": "sign_out"}),
    ("log me out", "power", {"action": "sign_out"}),
]
NOT_COMMANDS = [
    "what time is it?",
    "calculate (2 + 3) * 4",
    "add note buy milk",
    "list my notes",
    "search for python news",  # no engine: that is the web_search skill's job
    "how do I open file explorer?",
    "what does open source mean",
    "open source software is great",
    "open notepad and calculator",  # two things: the model handles that
    "tell me a joke",
    "play some jazz",
    "what is the volume?",
    "lock the door",
    "restart the song",
    "remember to close the window",
    "the volume is too loud",
    "open",
    "close",
    "Volume to 150",
    "",
    "   ",
]


@pytest.mark.parametrize(("text", "skill", "arguments"), COMMANDS)
def test_plain_commands_are_routed(text: str, skill: str, arguments: dict[str, Any]) -> None:
    assert route(text) == Command(skill, arguments)


@pytest.mark.parametrize("text", NOT_COMMANDS)
def test_everything_else_goes_to_the_model(text: str) -> None:
    assert route(text) is None


def test_every_routed_skill_exists(registry: SkillRegistry) -> None:
    for text, skill, arguments in COMMANDS:
        found = registry.get(skill)
        assert found is not None, text
        assert set(arguments) <= set(found.parameters["properties"]), text


def test_strip_politeness() -> None:
    assert strip_politeness("Hey Neon, could you please open Notepad for me, please?") == "open Notepad"
    assert strip_politeness("Neon: volume up now!") == "volume up"
    assert strip_politeness("  just   pause  ") == "pause"


@pytest.mark.parametrize(
    ("text", "value"),
    [("40", 40), ("0", 0), ("100", 100), ("101", None), ("forty", 40), ("forty-five", 45), ("forty five", 45),
     ("a hundred", 100), ("max", 100), ("half", 50), ("40 percent", 40), ("ten%", 10), ("twenty twenty", None),
     ("loud", None)],
)  # fmt: skip
def test_number(text: str, value: int | None) -> None:
    assert number(text) == value


# -- in the agent ------------------------------------------------------------------------------


def agent_with(tmp_path: Path, script: list[Any] | None = None) -> tuple[Agent, MockProvider]:
    provider = MockProvider(script if script is not None else [])
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=provider)
    return agent, provider


def test_a_command_runs_at_once_without_the_model(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent, provider = agent_with(tmp_path)  # an empty script: any call to the model would fail
    result = agent.chat("open notepad")
    assert result.reply == "Opened Notepad."
    assert result.ok and result.routed and result.steps == 0
    assert [(call.name, call.arguments) for call in result.skill_calls] == [("open_app", {"name": "notepad"})]
    assert provider.calls == []
    assert fake_pc.started == ["notepad.exe"]
    # Saved like a skill call, so the model knows about it later.
    assert agent.memory.messages == [
        {"role": "user", "content": "open notepad"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "open_app", "arguments": {"name": "notepad"}}}]},
        {"role": "tool", "content": "Opened Notepad.", "tool_name": "open_app"},
        {"role": "assistant", "content": "Opened Notepad."},
    ]  # fmt: skip
    assert (tmp_path / "data" / "history.json").exists()


def test_the_model_sees_earlier_commands(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent, provider = agent_with(tmp_path, ["You opened Notepad a moment ago."])
    agent.chat("open notepad")
    assert agent.chat("what did I just open?").reply == "You opened Notepad a moment ago."
    messages = provider.calls[0][0]
    assert {"role": "tool", "content": "Opened Notepad.", "tool_name": "open_app"} in messages


def test_other_messages_go_to_the_model_with_the_pc_skills(tmp_path: Path) -> None:
    agent, provider = agent_with(tmp_path, ["Hello!"])
    result = agent.chat("hello there")
    assert result.reply == "Hello!" and not result.routed
    tools = {tool["function"]["name"] for tool in provider.calls[0][1]}
    assert {"open_app", "close_app", "volume", "power", "search_in_browser"} <= tools


def test_a_failed_command_says_why_in_plain_words(tmp_path: Path) -> None:
    agent, provider = agent_with(tmp_path)
    result = agent.chat("volume up")  # not Windows here
    assert result.reply == NOT_WINDOWS
    assert result.ok and result.routed  # a normal reply (shown and spoken), not a crash
    assert not result.skill_calls[0].result.ok
    assert provider.calls == []


def test_works_with_the_offline_mock_provider(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path / "data"))
    assert agent.chat("lock my laptop").reply.startswith("I need your OK before I lock the computer")
    assert agent.chat("next song").reply == "Pressed next track."
    assert agent.chat("calculate 2+2").reply == "2+2 = 4"  # the model's rules still work


def test_a_broken_router_falls_back_to_the_model(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def broken(text: str) -> Command | None:
        raise RuntimeError("bug")

    registry = build_agent(Settings(provider="mock", data_dir=tmp_path)).skills
    agent = Agent(MockProvider(["From the model."]), registry, ConversationMemory(), router=broken)
    with caplog.at_level(logging.ERROR, logger="neon.core.agent"):
        assert agent.chat("open notepad").reply == "From the model."
    assert "The command router failed" in caplog.text


def test_a_command_for_a_missing_skill_goes_to_the_model(tmp_path: Path) -> None:
    registry = build_agent(Settings(provider="mock", data_dir=tmp_path)).skills
    agent = Agent(MockProvider(["From the model."]), registry, router=lambda text: Command("teleport", {}))
    assert agent.chat("teleport me").reply == "From the model."


def test_without_a_router_everything_goes_to_the_model(tmp_path: Path, fake_pc: FakeWindows) -> None:
    registry = build_agent(Settings(provider="mock", data_dir=tmp_path)).skills
    agent = Agent(MockProvider([ToolCall("open_app", {"name": "notepad"}), "Opened it."]), registry)
    result = agent.chat("open notepad")
    assert result.reply == "Opened it." and not result.routed
    assert fake_pc.started == ["notepad.exe"]


def test_ctrl_c_during_a_command_forgets_the_turn(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent, _ = agent_with(tmp_path)

    def ask(question: str) -> bool:
        raise KeyboardInterrupt

    agent.skills.context.ask = ask
    with pytest.raises(KeyboardInterrupt):
        agent.chat("shut down")
    assert agent.memory.messages == []
    assert fake_pc.commands == []


def test_model_errors_do_not_affect_commands(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent, _ = agent_with(tmp_path, [LLMError("Can't reach Ollama.")])
    assert agent.chat("mute").reply == "Muted the sound."  # no model needed
    assert agent.chat("hello").reply == "Can't reach Ollama."
