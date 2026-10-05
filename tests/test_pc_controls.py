"""Volume, media keys, brightness, screenshots, the battery and power, on a pretend Windows PC."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from neon.pc import controls
from neon.pc.controls import (
    BRIGHTNESS_SCRIPT,
    SCREENSHOT_SCRIPT,
    VK_MEDIA_NEXT_TRACK,
    VK_MEDIA_PLAY_PAUSE,
    VK_MEDIA_PREV_TRACK,
    VK_MEDIA_STOP,
    VK_VOLUME_DOWN,
    VK_VOLUME_UP,
    VOLUME_SCRIPT,
)
from neon.pc.mock import POWERSHELL, FakeWindows
from neon.pc.system import NOT_WINDOWS, powershell_command
from neon.skills.registry import SkillContext, SkillRegistry

SHUTDOWN = r"C:\Windows\System32\shutdown.exe"


class Answers:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.questions: list[str] = []

    def __call__(self, question: str) -> bool:
        self.questions.append(question)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


# -- volume ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "key", "presses", "reply"),
    [
        ({"action": "up"}, VK_VOLUME_UP, 5, "Turned the volume up by about 10%."),
        ({"action": "down"}, VK_VOLUME_DOWN, 5, "Turned the volume down by about 10%."),
        ({"action": "up", "percent": 20}, VK_VOLUME_UP, 10, "Turned the volume up by about 20%."),
        ({"action": "down", "percent": 7}, VK_VOLUME_DOWN, 4, "Turned the volume down by about 8%."),
        ({"action": "up", "percent": 1}, VK_VOLUME_UP, 1, "Turned the volume up by about 2%."),
    ],
)
def test_volume_up_and_down_press_the_volume_keys(
    fake_pc: FakeWindows, registry: SkillRegistry, arguments: dict[str, Any], key: int, presses: int, reply: str
) -> None:
    result = registry.execute("volume", arguments)
    assert result.output == reply
    assert fake_pc.keys == [key] * presses
    assert len(fake_pc.calls) == 2 * presses  # every press is released too
    assert fake_pc.commands == []  # instant: no PowerShell


def test_set_the_volume(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[VOLUME_SCRIPT] = "40 False\n"
    assert registry.execute("volume", {"action": "set", "percent": 40}).output == "Set the volume to 40%."
    assert fake_pc.values() == {"NEON_VOLUME_ACTION": "set", "NEON_VOLUME_LEVEL": "40"}
    assert fake_pc.commands == [powershell_command(POWERSHELL, VOLUME_SCRIPT)]  # exactly this, nothing else
    assert fake_pc.run_options[0]["creationflags"] == 0x08000000 and "shell" not in fake_pc.run_options[0]


def test_set_the_volume_reports_what_windows_says(fake_pc: FakeWindows) -> None:
    fake_pc.answers[VOLUME_SCRIPT] = "38 True"
    assert controls.change_volume(fake_pc, "set", 38) == "Set the volume to 38%. The sound is still muted."
    fake_pc.answers[VOLUME_SCRIPT] = "garbled"
    assert controls.change_volume(fake_pc, "set", 30) == "Set the volume to 30%."


def test_mute_and_unmute(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[VOLUME_SCRIPT] = lambda values: "35 True" if values["NEON_VOLUME_ACTION"] == "mute" else "35 False"
    assert registry.execute("volume", {"action": "mute"}).output == "Muted the sound."
    assert registry.execute("volume", {"action": "unmute"}).output == "Unmuted the sound. The volume is at 35%."
    assert [call[2] for call in fake_pc.calls] == [{"NEON_VOLUME_ACTION": "mute"}, {"NEON_VOLUME_ACTION": "unmute"}]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"action": "set"}, "What should I set the volume to?"),
        ({"action": "set", "percent": 150}, "The volume must be a whole number from 0 to 100."),
        ({"action": "up", "percent": 0}, "The volume step must be a whole number from 1 to 100."),
        ({"action": "louder"}, "'action' must be one of: up, down, set, mute, unmute"),
        ({"action": "set", "percent": "loud"}, "'percent' should be integer"),
    ],
)
def test_volume_mistakes(fake_pc: FakeWindows, registry: SkillRegistry, arguments: dict[str, Any], message: str) -> None:
    result = registry.execute("volume", arguments)
    assert not result.ok and message in result.output
    assert fake_pc.calls == []


def test_volume_failures_are_explained(fake_pc: FakeWindows) -> None:
    fake_pc.answers[VOLUME_SCRIPT] = (1, "", "Element not found. (Exception from HRESULT: 0x80070490)")
    with pytest.raises(controls.PCError) as caught:
        controls.change_volume(fake_pc, "mute")
    assert str(caught.value) == (
        "Windows couldn't change the volume (Element not found. (Exception from HRESULT: 0x80070490))."
    )


def test_the_volume_script_only_compiles_when_checked() -> None:
    assert "'check'" in VOLUME_SCRIPT
    assert VOLUME_SCRIPT.count("@'\n") == 1 and VOLUME_SCRIPT.count("\n'@\n") == 1  # a here-string, PowerShell-style
    csharp = VOLUME_SCRIPT.split("@'\n")[1].split("\n'@")[0]
    assert csharp.count("{") == csharp.count("}")
    assert "5CDF2C82-841E-4546-9722-0CF74078229A" in csharp  # IAudioEndpointVolume


# -- media keys --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "key", "reply"),
    [
        ("play_pause", VK_MEDIA_PLAY_PAUSE, "Pressed play/pause."),
        ("next", VK_MEDIA_NEXT_TRACK, "Pressed next track."),
        ("previous", VK_MEDIA_PREV_TRACK, "Pressed previous track."),
        ("stop", VK_MEDIA_STOP, "Pressed stop."),
    ],
)
def test_media_keys(fake_pc: FakeWindows, registry: SkillRegistry, action: str, key: int, reply: str) -> None:
    assert registry.execute("media_control", {"action": action}).output == reply
    assert fake_pc.calls == [("keybd_event", key, 0, 1, 0), ("keybd_event", key, 0, 3, 0)]


# -- brightness ----------------------------------------------------------------------------


def brightness_at(fake: FakeWindows, level: int) -> None:
    def answer(values: dict[str, str]) -> str:
        after = values.get("NEON_BRIGHTNESS_LEVEL", str(level))
        return f"{level} {after}"

    fake.answers[BRIGHTNESS_SCRIPT] = answer


@pytest.mark.parametrize(
    ("current", "arguments", "target"),
    [
        (50, {"action": "set", "percent": 70}, 70),
        (50, {"action": "up"}, 60),
        (95, {"action": "up"}, 100),
        (50, {"action": "down", "percent": 30}, 20),
        (5, {"action": "down"}, 0),
        (40, {"action": "set", "percent": 0}, 0),
    ],
)
def test_brightness(
    fake_pc: FakeWindows, registry: SkillRegistry, current: int, arguments: dict[str, Any], target: int
) -> None:
    brightness_at(fake_pc, current)
    result = registry.execute("brightness", arguments)
    assert result.output == f"Set the screen brightness to {target}%."
    assert [call[2] for call in fake_pc.calls] == [
        {"NEON_BRIGHTNESS_ACTION": "get"},
        {"NEON_BRIGHTNESS_ACTION": "set", "NEON_BRIGHTNESS_LEVEL": str(target)},
    ]


def test_brightness_on_a_screen_that_cannot_do_it(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[BRIGHTNESS_SCRIPT] = "unsupported\n"
    result = registry.execute("brightness", {"action": "up"})
    assert result.output == (
        "Error: Windows can't change the brightness of this screen. It works for built-in laptop screens; "
        "for a separate monitor, use the buttons on the monitor."
    )
    assert len(fake_pc.calls) == 1  # nothing was set


def test_brightness_mistakes(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    assert "What should I set the brightness to?" in registry.execute("brightness", {"action": "set"}).output
    assert "from 0 to 100" in registry.execute("brightness", {"action": "set", "percent": 101}).output
    assert fake_pc.calls == []
    fake_pc.answers[BRIGHTNESS_SCRIPT] = "??"
    assert "Windows didn't say what the brightness is" in registry.execute("brightness", {"action": "up"}).output
    fake_pc.answers[BRIGHTNESS_SCRIPT] = (1, "", "Access denied")
    assert registry.execute("brightness", {"action": "up"}).output == (
        "Error: Windows couldn't change the brightness (Access denied)."
    )


def test_reading_the_brightness_changes_nothing(fake_pc: FakeWindows) -> None:
    brightness_at(fake_pc, 35)
    assert controls.current_brightness(fake_pc) == 35
    assert fake_pc.values() == {"NEON_BRIGHTNESS_ACTION": "get"}
    assert len(fake_pc.calls) == 1


# -- screenshots and the battery -------------------------------------------------------------------


def test_screenshot(
    fake_pc: FakeWindows, registry: SkillRegistry, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(controls, "now", lambda: datetime(2026, 10, 4, 18, 30, 15))
    saved = r"C:\Users\malhar\Pictures\Screenshots\Screenshot 2026-10-04 183015.png"
    fake_pc.answers[SCREENSHOT_SCRIPT] = saved + "\r\n"
    result = registry.execute("take_screenshot")
    assert result.output == f"Took a screenshot and saved it as {saved}"
    assert fake_pc.values() == {
        "NEON_SCREENSHOT_NAME": "Screenshot 2026-10-04 183015.png",
        "NEON_SCREENSHOT_FALLBACK": str(data_dir / "screenshots"),
    }


def test_screenshot_failures(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[SCREENSHOT_SCRIPT] = ""
    assert "didn't say where the screenshot was saved" in registry.execute("take_screenshot").output
    fake_pc.answers[SCREENSHOT_SCRIPT] = (1, "", "A generic error occurred in GDI+.")
    assert registry.execute("take_screenshot").output == (
        "Error: Windows couldn't take a screenshot (A generic error occurred in GDI+.)."
    )


@pytest.mark.parametrize(
    ("battery", "reply"),
    [
        ({"BatteryLifePercent": 80, "ACLineStatus": 0, "BatteryLifeTime": 0xFFFFFFFF}, "The battery is at 80%, on battery."),
        ({"BatteryLifePercent": 64, "ACLineStatus": 0, "BatteryLifeTime": 9000}, "The battery is at 64%, on battery, about 2 h 30 min left."),
        ({"BatteryLifePercent": 12, "ACLineStatus": 0, "BatteryLifeTime": 1500}, "The battery is at 12%, on battery, about 25 min left."),
        ({"BatteryLifePercent": 55, "ACLineStatus": 1, "BatteryFlag": 8}, "The battery is at 55%, charging."),
        ({"BatteryLifePercent": 100, "ACLineStatus": 1, "BatteryFlag": 1}, "The battery is at 100%, plugged in."),
        ({"BatteryLifePercent": 255, "ACLineStatus": 1, "BatteryFlag": 128}, "This PC has no battery: it runs on mains power."),
        ({"BatteryLifePercent": 255, "ACLineStatus": 255, "BatteryFlag": 255}, "This PC has no battery: it runs on mains power."),
        ({"BatteryLifePercent": 255, "ACLineStatus": 1, "BatteryFlag": 0}, "Windows doesn't know the battery level right now."),
    ],
)  # fmt: skip
def test_battery(fake_pc: FakeWindows, registry: SkillRegistry, battery: dict[str, int], reply: str) -> None:
    fake_pc.battery.update(battery)
    result = registry.execute("battery_status")
    assert result.output == reply
    assert fake_pc.calls == [("power status",)]
    assert not registry.get("battery_status").action  # reading the battery changes nothing


# -- lock, shut down, restart, sign out ------------------------------------------------------------------


def test_lock_after_a_yes(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    answers = Answers(True)
    registry.context.ask = answers
    assert registry.execute("power", {"action": "lock"}).output == "Locked the computer."
    assert answers.questions == ["Lock the computer now?"]
    assert fake_pc.calls == [("lock",)]


@pytest.mark.parametrize(
    ("action", "question", "arguments", "reply"),
    [
        ("shutdown", "Shut down the computer now?", ["/s", "/t", "0"], "Shutting down the computer now."),
        ("restart", "Restart the computer now?", ["/r", "/t", "0"], "Restarting the computer now."),
        ("sign_out", "Sign out of Windows now?", ["/l"], "Signing you out of Windows now."),
    ],
)
def test_shut_down_restart_and_sign_out_after_a_yes(
    fake_pc: FakeWindows, registry: SkillRegistry, action: str, question: str, arguments: list[str], reply: str
) -> None:
    answers = Answers(True)
    registry.context.ask = answers
    assert registry.execute("power", {"action": action}).output == reply
    assert answers.questions[0].startswith(question)
    assert "save" in answers.questions[0]
    # The full path (never whatever "shutdown" is first on PATH), and no /f: apps may still ask to save.
    assert fake_pc.commands == [[SHUTDOWN, *arguments]]
    assert "shell" not in fake_pc.run_options[0]


@pytest.mark.parametrize("action", ["lock", "shutdown", "restart", "sign_out"])
@pytest.mark.parametrize("answer", [False, RuntimeError("the window closed"), "yes"])
def test_nothing_happens_without_a_yes(fake_pc: FakeWindows, registry: SkillRegistry, action: str, answer: Any) -> None:
    registry.context.ask = Answers(answer)
    result = registry.execute("power", {"action": action})
    assert not result.ok
    assert result.output.startswith("Error: OK, I didn't ")
    assert fake_pc.calls == [] and fake_pc.commands == []


@pytest.mark.parametrize("action", ["lock", "shutdown", "restart", "sign_out"])
def test_nothing_happens_when_neon_cannot_ask(fake_pc: FakeWindows, registry: SkillRegistry, action: str) -> None:
    result = registry.execute("power", {"action": action})
    assert result.output.startswith("Error: I need your OK before I ")
    assert fake_pc.calls == []


def test_power_failures(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    registry.context.ask = Answers(True, True)
    fake_pc.lock_result = 0
    assert registry.execute("power", {"action": "lock"}).output == "Error: Windows didn't lock the computer."
    fake_pc.program_result = (1190, "", "A system shutdown has already been scheduled.(1190)")
    assert registry.execute("power", {"action": "shutdown"}).output == (
        "Error: Windows didn't shut down the computer (A system shutdown has already been scheduled.(1190))."
    )
    assert not registry.execute("power", {"action": "hibernate"}).ok


# -- not Windows -------------------------------------------------------------------------------------------

EVERY_PC_SKILL = [
    ("open_app", {"name": "notepad"}),
    ("close_app", {"name": "notepad"}),
    ("open_folder", {"folder": "downloads"}),
    ("open_website", {"site": "youtube"}),
    ("search_in_browser", {"query": "cats", "site": "youtube"}),
    ("volume", {"action": "up"}),
    ("volume", {"action": "set", "percent": 40}),
    ("media_control", {"action": "play_pause"}),
    ("brightness", {"action": "up"}),
    ("take_screenshot", {}),
    ("battery_status", {}),
    ("power", {"action": "lock"}),
    ("power", {"action": "shutdown"}),
]


@pytest.mark.parametrize(("name", "arguments"), EVERY_PC_SKILL)
def test_every_pc_skill_says_it_only_works_on_windows(registry: SkillRegistry, name: str, arguments: dict[str, Any]) -> None:
    from neon.pc import system as pc_system

    fake = FakeWindows(windows=False)
    pc_system.use(fake)  # the autouse fixture puts the previous one back
    registry.context.ask = Answers(True)
    result = registry.execute(name, arguments)
    assert result.output == f"Error: {NOT_WINDOWS}"
    assert fake.calls == [] and fake.commands == []


@pytest.mark.parametrize(("name", "arguments"), EVERY_PC_SKILL)
def test_the_default_in_tests_is_not_windows(registry: SkillRegistry, name: str, arguments: dict[str, Any]) -> None:
    result = registry.execute(name, arguments)
    assert result.output == "Error: PC control only works on Windows, so nothing was done."


def test_context_is_handed_to_skills_that_ask(registry: SkillRegistry) -> None:
    for name in ("close_app", "power", "take_screenshot"):
        assert registry.get(name).wants_context
    assert isinstance(registry.context, SkillContext)
