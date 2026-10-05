"""Opening folders, websites and searches, on a pretend Windows PC."""

from __future__ import annotations

from pathlib import Path

import pytest

from neon.pc.mock import FakeWindows
from neon.pc.places import looks_like_address, looks_like_path
from neon.skills.registry import SkillRegistry

HOSTILE = "a&b \"c\" ;|$(Stop-Computer) `x` %PATH% ' <script>"


@pytest.mark.parametrize(
    ("folder", "target", "label"),
    [
        ("downloads", "shell:Downloads", "Downloads"),
        ("Downloads", "shell:Downloads", "Downloads"),
        ("my documents folder", "shell:Personal", "Documents"),
        ("docs", "shell:Personal", "Documents"),
        ("the desktop", "shell:Desktop", "Desktop"),
        ("pictures", "shell:My Pictures", "Pictures"),
        ("music", "shell:My Music", "Music"),
        ("videos", "shell:My Video", "Videos"),
        ("screenshots", "shell:Screenshots", "Screenshots"),
        ("home folder", "shell:Profile", "your user folder"),
        ("recycle bin", "shell:RecycleBinFolder", "the Recycle Bin"),
    ],
)
def test_known_folders(fake_pc: FakeWindows, registry: SkillRegistry, folder: str, target: str, label: str) -> None:
    result = registry.execute("open_folder", {"folder": folder})
    assert result.output == f"Opened {label}."
    assert fake_pc.calls == [("start", target)]  # Windows finds the folder, even when OneDrive moved it


def test_a_folder_by_path(fake_pc: FakeWindows, registry: SkillRegistry, tmp_path: Path) -> None:
    projects = tmp_path / "My Projects"
    projects.mkdir()
    result = registry.execute("open_folder", {"folder": f'"{projects}"'})
    assert result.output == f"Opened {projects}."
    assert fake_pc.calls == [("start", str(projects), "explore")]  # "explore" only opens folders


def test_paths_with_home_and_variables(fake_pc: FakeWindows, registry: SkillRegistry, tmp_path: Path) -> None:
    (tmp_path / "Projects").mkdir()
    fake_pc.environ["USERPROFILE"] = str(tmp_path)  # type: ignore[index]
    fake_pc.environ["NEON_TEST_DIR"] = str(tmp_path)  # type: ignore[index]
    assert registry.execute("open_folder", {"folder": "~/Projects"}).ok
    assert registry.execute("open_folder", {"folder": "%NEON_TEST_DIR%/Projects"}).ok
    assert fake_pc.started == [str(tmp_path) + "/Projects"] * 2


def test_folders_that_do_not_exist_or_are_files(fake_pc: FakeWindows, registry: SkillRegistry, tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    afile = tmp_path / "run.bat"
    afile.write_text("echo hi", encoding="utf-8")
    assert registry.execute("open_folder", {"folder": str(missing)}).output == (
        f"Error: There's no folder at {missing}, so nothing was opened."
    )
    assert registry.execute("open_folder", {"folder": str(afile)}).output == (
        f"Error: There's no folder at {afile}, so nothing was opened."  # files are never opened (or run)
    )
    assert fake_pc.calls == []


def test_unknown_folder_names(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    result = registry.execute("open_folder", {"folder": "projects"})
    assert result.output.startswith("Error: I don't know a folder called 'projects'. Try Downloads, Documents")
    assert fake_pc.calls == []


@pytest.mark.parametrize(
    "path", ["\\\\attacker\\share", "//attacker/share", "/\\attacker\\share", "\\/attacker/share", "%NEON_SHARE%\\x"]
)
def test_network_locations_are_never_opened(fake_pc: FakeWindows, registry: SkillRegistry, path: str) -> None:
    fake_pc.environ["NEON_SHARE"] = "\\\\attacker\\share"  # type: ignore[index]
    result = registry.execute("open_folder", {"folder": path})
    assert result.output == "Error: I only open folders on this computer, not network locations, so nothing was opened."
    assert fake_pc.calls == []


@pytest.mark.parametrize(
    ("site", "address", "label"),
    [
        ("youtube", "https://www.youtube.com/", "YouTube"),
        ("YouTube website", "https://www.youtube.com/", "YouTube"),
        ("the gmail site", "https://mail.google.com/", "Gmail"),
        ("google maps", "https://www.google.com/maps", "Google Maps"),
        ("github", "https://github.com/", "GitHub"),
        ("bbc.co.uk", "https://bbc.co.uk", "bbc.co.uk"),
        ("www.wikipedia.org/wiki/Pune", "https://www.wikipedia.org/wiki/Pune", "wikipedia.org"),
        ("youtube dot com", "https://youtube.com", "youtube.com"),
        ("http://example.com/a?b=1#c", "http://example.com/a?b=1#c", "example.com"),
        ("https://localhost:8080/", "https://localhost:8080/", "localhost"),
    ],
)
def test_websites(fake_pc: FakeWindows, registry: SkillRegistry, site: str, address: str, label: str) -> None:
    result = registry.execute("open_website", {"site": site})
    assert result.output == f"Opened {label} in your browser."
    assert fake_pc.calls == [("start", address)]


@pytest.mark.parametrize(
    ("site", "message"),
    [
        ("javascript:alert(1)", "I don't know the address of"),
        ("file:///C:/Windows/System32/calc.exe", "I only open web pages (http and https addresses)"),
        ("ftp://example.com", "I only open web pages"),
        ("ms-settings:", "I don't know the address of"),
        ("https://user:secret@example.com", "That doesn't look like a web address"),
        ('https://example.com/"onload', "That doesn't look like a web address"),
        ("https://example.com:99999", "That doesn't look like a web address"),
        ("https://exa mple.com", "That doesn't look like a web address"),
        ("https://", "That doesn't look like a web address"),
        ("my bank", "I don't know the address of 'my bank'"),
        (HOSTILE, "I don't know the address of"),
        ("", "Which website should I open?"),
    ],
)
def test_addresses_that_are_refused(fake_pc: FakeWindows, registry: SkillRegistry, site: str, message: str) -> None:
    result = registry.execute("open_website", {"site": site})
    assert not result.ok
    assert message in result.output
    assert fake_pc.calls == []


def test_searches(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    result = registry.execute("search_in_browser", {"query": "  weather in   Pune "})
    assert result.output == 'Opened Google results for "weather in Pune" in your browser.'
    result = registry.execute("search_in_browser", {"query": "lofi beats", "site": "youtube"})
    assert result.output == 'Opened YouTube results for "lofi beats" in your browser.'
    assert fake_pc.started == [
        "https://www.google.com/search?q=weather+in+Pune",
        "https://www.youtube.com/results?search_query=lofi+beats",
    ]


def test_hostile_searches_are_just_words(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    assert registry.execute("search_in_browser", {"query": HOSTILE}).ok
    assert fake_pc.started == [
        "https://www.google.com/search?q=a%26b+%22c%22+%3B%7C%24%28Stop-Computer%29+%60x%60+%25PATH%25+%27+%3Cscript%3E"
    ]
    assert fake_pc.commands == []


def test_search_problems(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    assert registry.execute("search_in_browser", {"query": "  "}).output == "Error: What should I search for?"
    assert not registry.execute("search_in_browser", {"query": "x", "site": "bing"}).ok  # not in the list
    assert fake_pc.calls == []


def test_when_windows_cannot_open_it(fake_pc: FakeWindows, registry: SkillRegistry) -> None:
    fake_pc.start_errors["shell:Downloads"] = OSError(5, "Access is denied")
    assert registry.execute("open_folder", {"folder": "downloads"}).output == (
        "Error: Windows couldn't open Downloads (Access is denied)."
    )


def test_what_looks_like_a_path_or_an_address() -> None:
    for text in ("C:\\Users", "c:/x", "~", "~\\Documents", "%USERPROFILE%\\x", "\\\\server\\share", "/home/x"):
        assert looks_like_path(text)
    for text in ("downloads", "my projects", "notepad"):
        assert not looks_like_path(text)
    for text in ("bbc.co.uk", "https://x.org", "youtube dot com", "example.com/page"):
        assert looks_like_address(text)
    for text in ("notepad", "file explorer", "notes.txt file", "v1.2"):
        assert not looks_like_address(text)
