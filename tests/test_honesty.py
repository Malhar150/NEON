"""Neon never claims an action it did not do: the claim detector and the agent's guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from neon.config import Settings
from neon.core import DEFAULT_SYSTEM_PROMPT, Agent, build_agent
from neon.core.honesty import CANT_DO_THAT, claims_action, honest_reply
from neon.llm import MockProvider, ToolCall
from neon.memory import ConversationMemory
from neon.pc.mock import FakeWindows
from neon.skills import SkillError, SkillRegistry, skill
from neon.skills.registry import SkillContext, discover_skills

# The reply Malhar got after typing "open file explorer" (before Neon could open apps).
MADE_UP = (
    "I'm sorry, it seems I'm not connected to a search provider right now. Let me try to open "
    "File Explorer for you instead. Please wait for a moment... File Explorer has been opened."
)

CLAIMS = [
    MADE_UP,
    "Google Chrome has been opened.",
    "File Explorer has been opened for you.",
    "I've opened File Explorer.",
    "I opened Notepad for you.",
    "I have just launched Chrome.",
    "Sure! I've launched Spotify.",
    "Done! Notepad is now open.",
    "OK, I've turned up the volume.",
    "I turned it off.",
    "The volume has been turned up.",
    "The volume has been set to 40%.",
    "Your volume is now at 40%.",
    "Chrome has been closed.",
    "I closed Chrome.",
    "Opening File Explorer for you now.",
    "Opening File Explorer...",
    "Launching Notepad now!",
    "I'll open it for you now.",
    "Let me open Notepad for you.",
    "I've muted the sound.",
    "Your laptop has been locked.",
    "I took a screenshot and saved it to Pictures.",
    "I've gone ahead and opened YouTube for you.",
    "It's now open.",
    "Notepad is now running.",
    "- Notepad has been opened.",
    "Sure. I’ve opened Calculator.",
    "Brightness has been lowered to 50%.",
    "Your screenshot has been saved.",
    "Here you go.\nI've opened the Downloads folder.",
]

NORMAL_ANSWERS = [
    "The Suez Canal was opened in 1869.",
    "The bridge has been opened to traffic since 2010.",
    "Apple launched the first iPhone in 2007.",
    "SpaceX has launched another rocket this week.",
    "The store has been closed since March.",
    "To open File Explorer, press Windows + E.",
    "You can open Notepad from the Start menu.",
    "I can't open apps yet.",
    CANT_DO_THAT,
    "I haven't opened anything.",
    "I have not closed it.",
    "I didn't launch anything.",
    "Shall I open it?",
    "Opening a file in Python is easy: use open().",
    "Opening hours are 9 to 5, so it's closed now.",
    "Make sure the file has been closed.",
    "Check whether the app has been closed.",
    "Has the window been closed?",
    "If the volume has been muted, press the mute key again.",
    "When I opened the settings yesterday, it worked.",
    "Let me explain how that works.",
    "Let me start by saying hello.",
    "I'll open with a quick summary.",
    "Python 3.12 has been released.",
    "It is Sunday, 4 October 2026, 18:30 local time.",
    "6 times 7 is 42.",
    "Saved note #1: buy milk",
    "The museum is now open to the public on Sundays.",
    "Web search isn't set up yet, so I couldn't search for that.",
    "Press Ctrl+S to save. The file is saved to Documents.",
    "Sorry, I can't open apps. Try opening it from the Start menu.",
    "The volume is at 40%.",
    "Your file was opened by another program.",
    "To take a screenshot, press Windows + Shift + S.",
    "",
]


@pytest.mark.parametrize("text", CLAIMS)
def test_claims_of_actions_are_recognized(text: str) -> None:
    assert claims_action(text)


@pytest.mark.parametrize("text", NORMAL_ANSWERS)
def test_normal_answers_are_not_claims(text: str) -> None:
    assert not claims_action(text)


def test_honest_reply() -> None:
    assert honest_reply([]) == CANT_DO_THAT
    assert honest_reply(["Error: No app called 'Fortnite' was found."]) == (
        "Sorry, that didn't work: No app called 'Fortnite' was found."
    )
    assert honest_reply(["", "Error: busy"]) == "Sorry, that didn't work: busy"


def test_the_system_prompt_asks_for_honesty() -> None:
    assert "Only say that something was done" in DEFAULT_SYSTEM_PROMPT
    assert "plainly that you can't do that yet" in DEFAULT_SYSTEM_PROMPT


# -- the guard in the agent loop ------------------------------------------------------


@skill(
    name="open_thing",
    description="Open a thing (a test action).",
    parameters={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    action=True,
)
def open_thing(name: str) -> str:
    if name == "missing":
        raise SkillError(f"No app called {name!r} was found.")
    return f"Opened {name}."


@pytest.fixture
def agent_parts(tmp_path: Path) -> tuple[SkillRegistry, ConversationMemory]:
    registry = discover_skills(SkillRegistry(context=SkillContext(data_dir=tmp_path / "data")))
    registry.register(open_thing)
    return registry, ConversationMemory(tmp_path / "data" / "history.json")


def chat(parts: tuple[SkillRegistry, ConversationMemory], script: list, text: str = "open file explorer"):  # type: ignore[no-untyped-def]
    registry, memory = parts
    return Agent(MockProvider(script), registry, memory).chat(text), memory


def test_a_made_up_action_is_replaced(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, memory = chat(agent_parts, ["Google Chrome has been opened."], "open chrome")
    assert result.reply == CANT_DO_THAT
    assert result.corrected and result.ok
    # The history keeps the honest reply, so the model does not believe it opened anything.
    assert memory.messages[-1] == {"role": "assistant", "content": CANT_DO_THAT}


def test_malhars_case_web_search_then_a_made_up_action(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, _ = chat(agent_parts, [ToolCall("web_search", {"query": "open file explorer"}), MADE_UP])
    assert [call.name for call in result.skill_calls] == ["web_search"]
    assert not result.skill_calls[0].result.ok
    assert result.reply == CANT_DO_THAT  # not the web search error: that is not why nothing opened
    assert result.corrected


def test_a_read_only_skill_does_not_make_a_claim_true(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, _ = chat(agent_parts, [ToolCall("calculator", {"expression": "1+1"}), "I've opened Notepad for you."])
    assert result.skill_calls[0].result.ok
    assert result.reply == CANT_DO_THAT


def test_a_claim_backed_by_an_action_skill_is_kept(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, _ = chat(agent_parts, [ToolCall("open_thing", {"name": "Notepad"}), "I've opened Notepad for you."])
    assert result.reply == "I've opened Notepad for you."
    assert not result.corrected


def test_a_failed_action_is_explained(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, _ = chat(agent_parts, [ToolCall("open_thing", {"name": "missing"}), "The app has been opened."])
    assert result.reply == "Sorry, that didn't work: No app called 'missing' was found."
    assert result.corrected


def test_normal_answers_pass_through(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    for text in ("To open File Explorer, press Windows + E.", "The Suez Canal was opened in 1869."):
        result, _ = chat(agent_parts, [text], "tell me something")
        assert result.reply == text
        assert not result.corrected


def test_saving_a_note_counts_as_an_action(agent_parts: tuple[SkillRegistry, ConversationMemory]) -> None:
    result, _ = chat(agent_parts, [ToolCall("add_note", {"text": "milk"}), "Your note has been saved."], "note milk")
    assert result.reply == "Your note has been saved."
    result, _ = chat(agent_parts, ["Your note has been saved."], "note eggs")
    assert result.reply == CANT_DO_THAT


# -- with the real PC skills ------------------------------------------------------------------


def pc_agent(tmp_path: Path, script: list) -> Agent:  # type: ignore[type-arg]
    return build_agent(Settings(provider="mock", data_dir=tmp_path / "data"), provider=MockProvider(script))


def test_a_real_open_backs_up_the_claim(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = pc_agent(tmp_path, [ToolCall("open_app", {"name": "file explorer"}), "I've opened File Explorer for you."])
    result = agent.chat("could you get file explorer up on screen")  # not a plain command: the model decides
    assert not result.routed
    assert result.reply == "I've opened File Explorer for you."
    assert not result.corrected
    assert fake_pc.started == [r"C:\Windows\explorer.exe"]


def test_a_claim_without_the_skill_is_still_caught(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = pc_agent(tmp_path, ["File Explorer is now open."])
    result = agent.chat("could you get file explorer up on screen")
    assert result.reply == CANT_DO_THAT
    assert result.corrected
    assert fake_pc.calls == []  # and indeed nothing was opened


def test_a_failed_pc_skill_is_explained_not_hidden(tmp_path: Path) -> None:
    agent = pc_agent(tmp_path, [ToolCall("open_app", {"name": "notepad"}), "Notepad has been opened."])
    result = agent.chat("could you get notepad going")  # not Windows here, so open_app fails
    assert result.reply == "Sorry, that didn't work: PC control only works on Windows, so nothing was done."
    assert result.corrected


def test_reading_the_battery_does_not_make_a_lock_claim_true(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = pc_agent(tmp_path, [ToolCall("battery_status", {}), "I've locked your computer."])
    result = agent.chat("check my battery and then secure my machine")
    assert result.reply == CANT_DO_THAT
    assert ("lock",) not in fake_pc.calls


def test_a_declined_power_action_cannot_be_claimed(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = pc_agent(tmp_path, [ToolCall("power", {"action": "shutdown"}), "Shutting down your computer now."])
    agent.skills.context.ask = lambda question: False
    result = agent.chat("I'm done for today, power everything off")
    assert result.reply == "Sorry, that didn't work: OK, I didn't shut down the computer."
    assert fake_pc.commands == []


def test_plain_commands_are_answered_by_the_skill_itself(tmp_path: Path, fake_pc: FakeWindows) -> None:
    agent = pc_agent(tmp_path, [])
    result = agent.chat("open file explorer")  # Malhar's request: now it really opens
    assert result.routed and result.reply == "Opened File Explorer."
    assert fake_pc.started == [r"C:\Windows\explorer.exe"]
    assert not result.corrected


# -- reminders, timers and alarms (Stage 5) ------------------------------------------------------

REMINDER_CLAIMS = [
    "I've set a reminder for 6pm to call mom.",
    "Sure! I set a timer for 5 minutes.",
    "I have cancelled all your reminders.",
    "Reminder set for 6pm.",
    "Done! Your 5-minute timer has been started.",
    "Your alarm for 7am is set.",
    "All reminders have been cancelled.",
    "OK, I'll remind you at 6pm to call mom.",
    "I will remind you to drink water in 20 minutes.",
    "Setting a timer for 5 minutes.",
    "Let me set a reminder for you.",
    "I'll start a 10 minute timer now.",
]
REMINDER_ANSWERS = [
    "You have no reminders set.",
    "No reminders are set.",
    "There are no timers set right now.",
    "What reminders are set?",
    "Reminders only go off while Neon is open.",
    "To set a reminder, say: remind me in 20 minutes to drink water.",
    "I can't set alarms on your phone.",
    "Is a timer set?",
]


@pytest.mark.parametrize("text", REMINDER_CLAIMS)
def test_reminder_claims_are_recognized(text: str) -> None:
    assert claims_action(text), text


@pytest.mark.parametrize("text", REMINDER_ANSWERS)
def test_reminder_answers_are_not_claims(text: str) -> None:
    assert not claims_action(text), text


def test_news_is_only_checked_for_first_person_claims() -> None:
    news = "The new Mumbai metro line has been opened."
    assert claims_action(news)
    assert not claims_action(news, announcements=False)
    assert claims_action("I've opened the metro website for you.", announcements=False)
    assert claims_action(MADE_UP, announcements=False)  # "Let me try to open File Explorer for you"


def test_malhars_case_after_a_search_that_worked(
    agent_parts: tuple[SkillRegistry, ConversationMemory], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "neon.skills.web_search.run_search",
        lambda query, max_results=5: [{"title": "File Explorer", "href": "https://support.microsoft.com", "body": "Press Win+E."}],
    )
    result, _ = chat(agent_parts, [ToolCall("web_search", {"query": "open file explorer"}), MADE_UP])
    assert result.skill_calls[0].result.ok
    assert result.corrected
    assert result.reply == CANT_DO_THAT
