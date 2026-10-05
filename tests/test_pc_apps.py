"""Opening and closing apps, on a pretend Windows PC (nothing is ever launched)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from neon.pc import apps
from neon.pc.apps import (
    CLOSE_SCRIPT,
    EXPLORER_WINDOWS_SCRIPT,
    START_APPS_SCRIPT,
    WINDOWS_SCRIPT,
    clean_name,
    closest_names,
    match_score,
)
from neon.pc.mock import FakeWindows
from neon.pc.system import PCError
from neon.skills.registry import SkillContext, SkillRegistry

STORE_APPS = (
    "Spotify\tSpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify\n"
    "WhatsApp\t5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App\n"
    "Calculator\tMicrosoft.WindowsCalculator_8wekyb3d8bbwe!App\n"
    'Broken\tbad"id\n'
    "no tab here\n"
)
OPEN_WINDOWS = [
    {"id": 101, "name": "notepad", "title": "notes.txt - Notepad", "description": "Notepad", "neon": False},
    {"id": 201, "name": "chrome", "title": "YouTube - Google Chrome", "description": "Google Chrome", "neon": False},
    {"id": 202, "name": "chrome", "title": "Gmail - Google Chrome", "description": "Google Chrome", "neon": False},
    {"id": 4242, "name": "python", "title": "NEON", "description": "Python", "neon": True},
    {"id": 300, "name": "WindowsTerminal", "title": "PowerShell", "description": "Windows Terminal", "neon": True},
    {"id": "x", "name": "bad"},
    "not a window",
]
HOSTILE_NAMES = [
    'notepad"; Remove-Item -Recurse C:\\ ; echo "',
    "calc & del /q C:\\*",
    "x | shutdown /s",
    "$(Stop-Computer)",
    "`whoami`; rm -rf ~",
]


class Answers:
    """Records each yes/no question and answers it."""

    def __init__(self, *answers: bool) -> None:
        self.answers = list(answers)
        self.questions: list[str] = []

    def __call__(self, question: str) -> bool:
        self.questions.append(question)
        return self.answers.pop(0)


def start_menu(tmp_path: Path, fake: FakeWindows, *names: str, user: bool = False) -> Path:
    """Start Menu shortcuts (empty files are enough: only their names matter)."""
    base = tmp_path / ("AppData" if user else "ProgramData")
    folder = base / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    fake.environ["APPDATA" if user else "ProgramData"] = str(base)  # type: ignore[index]
    return folder


def context(*answers: bool) -> tuple[SkillContext, Answers]:
    answer = Answers(*answers)
    return SkillContext(ask=answer), answer


# -- names -----------------------------------------------------------------------------


def test_clean_name() -> None:
    assert clean_name("  The NOTEPAD app ") == "notepad"
    assert clean_name("notepad.exe") == "notepad"
    assert clean_name("Tom’s Planner & Co.") == "toms planner and co"
    assert clean_name("Notepad++") == "notepad++"
    assert clean_name("the app") == ""


@pytest.mark.parametrize(
    ("query", "name", "low", "high"),
    [
        ("notepad", "Notepad", 1.0, 1.0),
        ("note pad", "Notepad", 0.95, 0.95),
        ("chrome", "Google Chrome", 0.85, 0.9),
        ("vlc", "VLC media player", 0.8, 0.9),
        ("sound settings", "Settings", 0.76, 0.85),
        ("spotfy", "Spotify", 0.75, 0.85),
        ("word", "WordPad", 0.8, 0.8),
        ("fortnite", "Notepad", 0.0, 0.5),
        ("", "Notepad", 0.0, 0.0),
    ],
)
def test_match_score(query: str, name: str, low: float, high: float) -> None:
    assert low <= match_score(query, name) <= high


def test_closest_names() -> None:
    names = ["Notepad", "Notepad++", "Paint", "notepad", "Calculator"]
    assert closest_names("notepd", names) == ["Notepad", "Notepad++"]
    assert closest_names("zzzz", names) == []


# -- opening ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "target", "label"),
    [
        ("notepad", "notepad.exe", "Notepad"),
        ("File Explorer", r"C:\Windows\explorer.exe", "File Explorer"),
        ("explorer", r"C:\Windows\explorer.exe", "File Explorer"),
        ("calc", "calc.exe", "Calculator"),
        ("the calculator app", "calc.exe", "Calculator"),
        ("Paint", "mspaint.exe", "Paint"),
        ("settings", "ms-settings:", "Settings"),
        ("task manager", "taskmgr.exe", "Task Manager"),
        ("cmd", "cmd.exe", "Command Prompt"),
        ("PowerShell", "powershell.exe", "PowerShell"),
        ("control panel", "control.exe", "Control Panel"),
        ("snipping tool", "SnippingTool.exe", "Snipping Tool"),
        ("camera", "microsoft.windows.camera:", "Camera"),
        ("microsoft store", "ms-windows-store:", "Microsoft Store"),
        ("edge", "msedge.exe", "Microsoft Edge"),
    ],
)
def test_built_in_apps(fake_pc: FakeWindows, registry: SkillRegistry, name: str, target: str, label: str) -> None:
    result = registry.execute("open_app", {"name": name})
    assert result.ok, result.output
    assert result.output == f"Opened {label}."
    assert fake_pc.calls == [("start", target)]  # straight away: no searching, no PowerShell


def test_start_menu_shortcuts(fake_pc: FakeWindows, registry: SkillRegistry, tmp_path: Path) -> None:
    common = start_menu(
        tmp_path,
        fake_pc,
        "Google Chrome.lnk",
        "Chrome Apps/Chrome Help.lnk",
        "Google Chrome/Uninstall Google Chrome.lnk",
        "VideoLAN/VLC media player.lnk",
        "VideoLAN/Documentation.lnk",
        "VideoLAN/Release Notes.lnk",
        "readme.txt",
    )
    start_menu(tmp_path, fake_pc, "Discord Inc/Discord.lnk", user=True)
    assert registry.execute("open_app", {"name": "chrome"}).output == "Opened Google Chrome."
    assert registry.execute("open_app", {"name": "VLC"}).output == "Opened VLC media player."
    assert registry.execute("open_app", {"name": "discord"}).output == "Opened Discord."
    assert fake_pc.started[:2] == [str(common / "Google Chrome.lnk"), str(common / "VideoLAN" / "VLC media player.lnk")]
    assert fake_pc.started[2].endswith(str(Path("Discord Inc") / "Discord.lnk"))
    assert fake_pc.scripts == []  # found in the Start Menu, so Windows was not asked


def test_store_apps(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[START_APPS_SCRIPT] = STORE_APPS
    result = registry.execute("open_app", {"name": "spotfy"})  # a typo still finds it
    assert result.output == "Opened Spotify."
    assert fake_pc.started == [r"shell:AppsFolder\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"]
    assert fake_pc.scripts == [START_APPS_SCRIPT]
    assert fake_pc.values() == {}  # the name is matched here, never sent to PowerShell


def test_nothing_matches_says_so_with_the_closest(fake_pc: FakeWindows, registry: SkillRegistry, tmp_path: Path) -> None:
    start_menu(tmp_path, fake_pc, "Fortinet VPN.lnk", "Steam/Steam.lnk")
    fake_pc.answers[START_APPS_SCRIPT] = STORE_APPS
    result = registry.execute("open_app", {"name": "Fortnite"})
    assert not result.ok
    assert result.output == (
        "Error: I couldn't find an app called 'Fortnite' on this PC, so nothing was opened. "
        "The closest matches are: Fortinet VPN."
    )
    assert fake_pc.started == []


def test_nothing_close_at_all(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    result = registry.execute("open_app", {"name": "qqqqqqq"})
    assert result.output == "Error: I couldn't find an app called 'qqqqqqq' on this PC, so nothing was opened."


def test_a_built_in_app_that_will_not_open_is_looked_for_elsewhere(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.start_errors["wt.exe"] = FileNotFoundError(2, "The system cannot find the file specified")
    fake_pc.answers[START_APPS_SCRIPT] = "Terminal\tMicrosoft.WindowsTerminal_8wekyb3d8bbwe!App\n"
    assert registry.execute("open_app", {"name": "terminal"}).output == "Opened Terminal."
    assert fake_pc.started == ["wt.exe", r"shell:AppsFolder\Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"]


def test_when_windows_cannot_open_it_neon_says_so(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.start_errors["wt.exe"] = FileNotFoundError(2, "The system cannot find the file specified")
    result = registry.execute("open_app", {"name": "windows terminal"})
    assert result.output == (
        "Error: Windows couldn't open Windows Terminal (The system cannot find the file specified), "
        "so nothing was opened."
    )


def test_a_failing_app_list_is_not_a_crash(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.answers[START_APPS_SCRIPT] = (1, "", "Get-StartApps : The term 'Get-StartApps' is not recognized")
    result = registry.execute("open_app", {"name": "spotify"})
    assert result.output.startswith("Error: I couldn't find an app called 'spotify'")


def test_an_empty_name(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    assert registry.execute("open_app", {"name": " the app "}).output == (
        "Error: Which app should I open? Say its name, for example 'open notepad'."
    )
    assert fake_pc.calls == []


def test_find_app_only_looks(fake_pc: FakeWindows, tmp_path: Path) -> None:
    """The resolver behind "open X" names the app without opening anything."""
    notepad = apps.find_app(fake_pc, "notepad")
    assert (notepad.name, notepad.target, notepad.source) == ("Notepad", "notepad.exe", apps.BUILT_IN)
    explorer = apps.find_app(fake_pc, "file explorer")
    assert (explorer.name, explorer.target) == ("File Explorer", r"C:\Windows\explorer.exe")
    assert fake_pc.calls == []  # no searching for built-in apps

    common = start_menu(tmp_path, fake_pc, "VideoLAN/VLC media player.lnk")
    fake_pc.answers[START_APPS_SCRIPT] = STORE_APPS
    vlc = apps.find_app(fake_pc, "vlc")
    assert (vlc.name, vlc.target, vlc.source) == ("VLC media player", str(common / "VideoLAN" / "VLC media player.lnk"), apps.SHORTCUT)
    spotify = apps.find_app(fake_pc, "spotify")
    assert (spotify.target, spotify.source) == (r"shell:AppsFolder\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", apps.STORE)
    with pytest.raises(PCError) as missing:
        apps.find_app(fake_pc, "vlcc player")
    assert str(missing.value).startswith(
        "I couldn't find an app called 'vlcc player' on this PC, so nothing was opened. "
        "The closest matches are: VLC media player"
    )
    assert fake_pc.started == []  # nothing was ever opened
    assert fake_pc.scripts == [START_APPS_SCRIPT, START_APPS_SCRIPT]  # only listed, for Spotify and the miss


def test_find_app_elsewhere() -> None:
    with pytest.raises(PCError, match="only works on Windows"):
        apps.find_app(FakeWindows(windows=False), "notepad")


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_hostile_names_are_only_ever_names(fake_pc: FakeWindows, registry: SkillRegistry, name: str) -> None:
    fake_pc.answers[START_APPS_SCRIPT] = STORE_APPS
    result = registry.execute("open_app", {"name": name})
    assert not result.ok
    assert fake_pc.started == []
    assert fake_pc.scripts == [START_APPS_SCRIPT]  # a fixed script; the name never reaches it
    assert all("shell" not in options for options in fake_pc.run_options)
    assert all(name not in " ".join(command) for command in fake_pc.commands)


# -- closing ------------------------------------------------------------------------------------


def windows_open(fake: FakeWindows, windows: list[Any] = OPEN_WINDOWS) -> None:
    fake.answers[WINDOWS_SCRIPT] = json.dumps(windows)


def test_close_asks_first_then_closes_every_window_of_the_app(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    fake_pc.answers[CLOSE_SCRIPT] = "2 2\n"
    ask, answers = context(True)
    assert apps.close_app(fake_pc, "chrome", ask) == "Closed Google Chrome."
    assert answers.questions == ["Close Google Chrome (2 windows)?"]
    assert fake_pc.scripts == [WINDOWS_SCRIPT, CLOSE_SCRIPT]
    assert fake_pc.values(0) == {"NEON_PID": "4242"}  # so Neon's own windows are marked
    assert fake_pc.values(1) == {"NEON_CLOSE_IDS": "201,202"}


def test_no_means_nothing_is_closed(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    ask, answers = context(False)
    with pytest.raises(PCError, match=r"^OK, I didn't close Notepad\.$"):
        apps.close_app(fake_pc, "notepad", ask)
    assert answers.questions == ["Close Notepad?"]
    assert CLOSE_SCRIPT not in fake_pc.scripts


def test_without_a_way_to_ask_nothing_is_closed(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    windows_open(fake_pc)
    result = registry.execute("close_app", {"name": "notepad"})
    assert result.output == (
        "Error: I need your OK before I close Notepad, and I can't ask you here, so nothing was done."
    )
    assert CLOSE_SCRIPT not in fake_pc.scripts


def test_close_through_the_skill(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    windows_open(fake_pc)
    fake_pc.answers[CLOSE_SCRIPT] = "1 1"
    registry.context.ask = Answers(True)
    assert registry.execute("close_app", {"name": "Notepad"}).output == "Closed Notepad."


def test_close_by_window_title(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    fake_pc.answers[CLOSE_SCRIPT] = "1 1"
    ask, answers = context(True)
    assert apps.close_app(fake_pc, "notes", ask) == "Closed Notepad."
    assert fake_pc.values() == {"NEON_CLOSE_IDS": "101"}


def test_an_app_that_asks_to_save_first(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    fake_pc.answers[CLOSE_SCRIPT] = "1 0"
    ask, _ = context(True)
    assert apps.close_app(fake_pc, "notepad", ask) == (
        "Asked Notepad to close. It's still open, probably asking whether to save your work."
    )
    fake_pc.answers[CLOSE_SCRIPT] = "0 0"
    ask, _ = context(True)
    with pytest.raises(PCError, match="Notepad didn't respond to being closed, so it's still open."):
        apps.close_app(fake_pc, "notepad", ask)


def test_no_open_app_matches(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    ask, answers = context()
    with pytest.raises(PCError) as caught:
        apps.close_app(fake_pc, "spotify", ask)
    assert str(caught.value) == (
        "No open app matches 'spotify', so nothing was closed. Open apps: Google Chrome, Notepad."
    )  # Neon's own windows are not offered
    assert answers.questions == []


def test_neon_never_closes_itself_or_its_terminal(fake_pc: FakeWindows) -> None:
    windows_open(fake_pc)
    ask, answers = context(True)
    with pytest.raises(PCError, match="I can't close Windows Terminal: NEON is running in it."):
        apps.close_app(fake_pc, "windows terminal", ask)
    with pytest.raises(PCError, match="I can't close Python: NEON is running in it."):
        apps.close_app(fake_pc, "python", ask)
    assert answers.questions == []
    assert CLOSE_SCRIPT not in fake_pc.scripts


def test_a_single_window_list_and_bad_answers(fake_pc: FakeWindows) -> None:
    fake_pc.answers[WINDOWS_SCRIPT] = json.dumps(OPEN_WINDOWS[0])  # PowerShell sends one object, not a list
    fake_pc.answers[CLOSE_SCRIPT] = "nonsense"
    ask, _ = context(True)
    with pytest.raises(PCError, match="didn't respond"):
        apps.close_app(fake_pc, "notepad", ask)
    fake_pc.answers[WINDOWS_SCRIPT] = "not json"
    with pytest.raises(PCError, match=r"^Windows didn't say which apps are open, so nothing was closed\.$"):
        apps.close_app(fake_pc, "notepad", ask)
    fake_pc.answers[WINDOWS_SCRIPT] = (1, "", "Access is denied")
    with pytest.raises(PCError, match=r"Windows didn't say which apps are open \(Access is denied\)"):
        apps.close_app(fake_pc, "notepad", ask)


def test_close_file_explorer_windows(fake_pc: FakeWindows) -> None:
    fake_pc.answers[EXPLORER_WINDOWS_SCRIPT] = lambda values: "2" if values["NEON_EXPLORER_ACTION"] else ""
    ask, answers = context(True)
    assert apps.close_app(fake_pc, "file explorer", ask) == "Closed File Explorer."
    assert answers.questions == ["Close all 2 File Explorer windows?"]
    assert [values["NEON_EXPLORER_ACTION"] for _, _, values in fake_pc.calls] == ["count", "close"]

    fake_pc.answers[EXPLORER_WINDOWS_SCRIPT] = "0"
    with pytest.raises(PCError, match="No File Explorer windows are open"):
        apps.close_app(fake_pc, "explorer", ask)
    fake_pc.answers[EXPLORER_WINDOWS_SCRIPT] = "1"
    ask, answers = context(False)
    with pytest.raises(PCError, match=r"^OK, I didn't close the File Explorer window\.$"):
        apps.close_app(fake_pc, "explorer", ask)


def test_an_empty_name_to_close(fake_pc: FakeWindows) -> None:
    with pytest.raises(PCError, match="Which app should I close?"):
        apps.close_app(fake_pc, "  ", None)


@pytest.mark.parametrize("name", [*HOSTILE_NAMES, 'notepad"; Stop-Computer; "'])
def test_hostile_names_to_close(fake_pc: FakeWindows, name: str) -> None:
    windows_open(fake_pc)
    fake_pc.answers[CLOSE_SCRIPT] = "1 1"
    ask, _ = context(True)
    try:
        apps.close_app(fake_pc, name, ask)
    except PCError:
        pass
    assert set(fake_pc.scripts) <= {WINDOWS_SCRIPT, CLOSE_SCRIPT}
    for _, _, values in fake_pc.calls:
        for value in values.values():
            assert re.fullmatch(r"\d+(?:,\d+)*", value)  # only process numbers ever reach PowerShell


def test_the_scripts_never_contain_user_text() -> None:
    for script in (START_APPS_SCRIPT, WINDOWS_SCRIPT, CLOSE_SCRIPT, EXPLORER_WINDOWS_SCRIPT):
        assert "{" in script and script.count("{") == script.count("}")
        assert "$env:NEON_" in script or script is START_APPS_SCRIPT
        assert "Invoke-Expression" not in script and "iex " not in script
