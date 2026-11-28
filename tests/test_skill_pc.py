"""PC-control skills, tested with a fake operating system (nothing really runs)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from neon import system
from neon.skills.pc import site_to_url
from neon.skills.registry import SkillContext, SkillRegistry, discover_skills


class FakeOS:
    def __init__(self, windows: bool = True) -> None:
        self.windows = windows
        self.launched: list[str] = []
        self.urls: list[str] = []
        self.keys: list[tuple[int, int]] = []
        self.commands: list[list[str]] = []
        self.locked = 0
        self.fail_run = False

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(system, "is_windows", lambda: self.windows)
        monkeypatch.setattr(system, "launch", self.launch)
        monkeypatch.setattr(system, "open_url", lambda url: self.urls.append(url) or True)
        monkeypatch.setattr(system, "press_key", self.press_key)
        monkeypatch.setattr(system, "lock_workstation", self.lock)
        monkeypatch.setattr(system, "run", self.run)
        monkeypatch.setattr(system, "battery", lambda: system.Battery(percent=76, plugged_in=False))
        monkeypatch.setattr(system, "disk_usage", lambda path: (120e9, 512e9))
        monkeypatch.setattr(system, "home_drive", lambda: "C:\\")

    def launch(self, target: str) -> None:
        system.require_windows("Opening apps")
        self.launched.append(target)

    def press_key(self, vk: int, times: int = 1) -> None:
        system.require_windows("Media")
        self.keys.append((vk, times))

    def lock(self) -> None:
        system.require_windows("Locking")
        self.locked += 1

    def run(self, command: list[str]) -> str:
        if self.fail_run:
            raise OSError("nothing to abort")
        self.commands.append(command)
        return ""


@pytest.fixture
def fake_os(monkeypatch: pytest.MonkeyPatch) -> FakeOS:
    fake = FakeOS()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def answers() -> list[bool]:
    return []


@pytest.fixture
def pc(data_dir: Path, answers: list[bool]) -> SkillRegistry:
    """Registry whose confirmer pops pre-set answers (default: yes)."""
    return discover_skills(
        SkillRegistry(
            context=SkillContext(data_dir=data_dir),
            confirm=lambda question: answers.pop(0) if answers else True,
        )
    )


@pytest.mark.parametrize(
    ("spoken", "target"),
    [
        ("notepad", "notepad.exe"),
        ("Open the Calculator app", None),  # not a name; the model passes just the name
        ("VS Code", "code"),
        ("visual studio code", "code"),
        ("the spotify app", "spotify:"),
        ("  Google   Chrome ", "chrome.exe"),
        ("settings", "ms-settings:"),
    ],
)
def test_open_app(fake_os: FakeOS, pc: SkillRegistry, spoken: str, target: str | None) -> None:
    result = pc.execute("open_app", {"name": spoken})
    if target is None:
        assert not result.ok and "Known apps" in result.output
        assert fake_os.launched == []
    else:
        assert result.ok, result.output
        assert fake_os.launched == [target]


def test_unknown_apps_are_never_launched(fake_os: FakeOS, pc: SkillRegistry) -> None:
    for name in ("format c:", "rm -rf", "C:\\Windows\\System32\\cmd.exe /c del *"):
        assert not pc.execute("open_app", {"name": name}).ok
    assert fake_os.launched == []


def test_custom_apps_from_apps_json(fake_os: FakeOS, pc: SkillRegistry, data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    (data_dir / "apps.json").write_text(
        json.dumps({"apps": {"IntelliJ": "C:\\JetBrains\\idea64.exe", "bad": 5}}), encoding="utf-8"
    )
    assert pc.execute("open_app", {"name": "intellij"}).ok
    assert fake_os.launched == ["C:\\JetBrains\\idea64.exe"]
    assert "intellij" in pc.execute("open_app", {"name": "nope"}).output


def test_open_app_on_other_systems_explains(monkeypatch: pytest.MonkeyPatch, pc: SkillRegistry) -> None:
    FakeOS(windows=False).install(monkeypatch)
    result = pc.execute("open_app", {"name": "notepad"})
    assert not result.ok and "only works on Windows" in result.output


@pytest.mark.parametrize(
    ("site", "url"),
    [
        ("YouTube", "https://www.youtube.com"),
        ("youtube.com", "https://www.youtube.com"),
        ("srm academia", "https://academia.srmist.edu.in"),
        ("example.org/page", "https://example.org/page"),
        ("https://github.com/Malhar150/NEON", "https://github.com/Malhar150/NEON"),
    ],
)
def test_site_to_url(site: str, url: str) -> None:
    assert site_to_url(site) == url


@pytest.mark.parametrize("site", ["", "best pizza near me", "file:///C:/secret.txt", "javascript:alert(1)"])
def test_site_to_url_rejects(site: str) -> None:
    with pytest.raises(Exception):
        site_to_url(site)


def test_open_website_and_browser_search(fake_os: FakeOS, pc: SkillRegistry) -> None:
    assert pc.execute("open_website", {"site": "gmail"}).ok
    result = pc.execute("browser_search", {"query": "lofi beats & chill", "site": "youtube"})
    assert result.ok
    assert fake_os.urls == [
        "https://mail.google.com",
        "https://www.youtube.com/results?search_query=lofi+beats+%26+chill",
    ]
    assert not pc.execute("browser_search", {"query": "x", "site": "bing"}).ok


def test_media_control(fake_os: FakeOS, pc: SkillRegistry) -> None:
    assert pc.execute("media_control", {"action": "play_pause"}).ok
    up = pc.execute("media_control", {"action": "volume_up", "steps": 10})
    assert up.ok and "20%" in up.output
    assert not pc.execute("media_control", {"action": "volume_down", "steps": 99}).ok
    assert fake_os.keys == [(system.VK_MEDIA_PLAY_PAUSE, 1), (system.VK_VOLUME_UP, 10)]


def test_lock_needs_no_confirmation(fake_os: FakeOS, pc: SkillRegistry, answers: list[bool]) -> None:
    answers.append(False)  # would refuse if asked
    assert pc.execute("lock_pc").ok
    assert fake_os.locked == 1


def test_shutdown_asks_first_and_respects_no(fake_os: FakeOS, pc: SkillRegistry, answers: list[bool]) -> None:
    answers.append(False)
    result = pc.execute("power_off", {"action": "shutdown"})
    assert not result.ok and "declined" in result.output
    assert fake_os.commands == []

    result = pc.execute("power_off", {"action": "restart"})
    assert result.ok
    assert fake_os.commands == [["shutdown", "/r", "/t", "30"]]


def test_shutdown_is_refused_without_a_way_to_confirm(fake_os: FakeOS, data_dir: Path) -> None:
    registry = discover_skills(SkillRegistry(context=SkillContext(data_dir=data_dir)))
    assert not registry.execute("power_off", {"action": "shutdown"}).ok
    assert fake_os.commands == []


def test_power_question_text(fake_os: FakeOS, data_dir: Path) -> None:
    asked: list[str] = []
    registry = discover_skills(
        SkillRegistry(context=SkillContext(data_dir=data_dir), confirm=lambda q: asked.append(q) or False)
    )
    registry.execute("power_off", {"action": "shutdown"})
    registry.execute("power_off", {"action": "sleep"})
    assert asked == ["Shut down the PC in 30 seconds?", "Put the PC to sleep now?"]


def test_cancel_shutdown(fake_os: FakeOS, pc: SkillRegistry) -> None:
    assert pc.execute("cancel_shutdown").output == "Cancelled the shutdown."
    fake_os.fail_run = True
    assert "no shutdown" in pc.execute("cancel_shutdown").output


def test_system_status(fake_os: FakeOS, pc: SkillRegistry) -> None:
    output = pc.execute("system_status").output
    assert "Battery: 76%, on battery." in output
    assert "120 GB free of 512 GB" in output
