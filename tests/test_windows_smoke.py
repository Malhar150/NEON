"""A safe check on a real Windows PC: Neon finds apps and its PowerShell scripts work.

Nothing is opened, closed or changed. The tests only look (which app "open
notepad" would open, which windows are open, the battery) and run Neon's own
scripts in modes that change nothing. They run on Windows (the Windows CI job
runs them on every push) and are skipped everywhere else.
"""

from __future__ import annotations

import ntpath
import os
import sys

import pytest

from neon.pc import apps, controls
from neon.pc.system import PCError, System

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="checks a real Windows PC")

# Quotes, ;, &, |, $(), backticks and %VARIABLES%: PowerShell must treat all of it as plain text.
HOSTILE = "\"'; Write-Output pwned; $(Write-Output pwned) & calc | more `whoami` %PATH% ${env:USERNAME}"


@pytest.fixture
def real_pc() -> System:
    """The real computer (the PC skills themselves use a pretend one in every other test)."""
    return System()


def test_this_is_windows(real_pc: System) -> None:
    assert real_pc.windows
    assert os.path.isfile(real_pc.powershell_program())


def test_notepad_resolves_without_opening_it(real_pc: System) -> None:
    app = apps.find_app(real_pc, "notepad")
    assert (app.name, app.target, app.source) == ("Notepad", "notepad.exe", apps.BUILT_IN)
    assert os.path.isfile(real_pc.windows_program("System32", "notepad.exe"))


def test_file_explorer_resolves_without_opening_it(real_pc: System) -> None:
    app = apps.find_app(real_pc, "file explorer")
    assert app.name == "File Explorer"
    assert ntpath.normcase(app.target) == ntpath.normcase(ntpath.join(os.environ["SystemRoot"], "explorer.exe"))
    assert os.path.isfile(app.target)


def test_values_reach_powershell_as_plain_text(real_pc: System) -> None:
    printed = real_pc.powershell("[Console]::Out.Write($env:NEON_TEXT)", {"NEON_TEXT": HOSTILE})
    assert printed == HOSTILE  # nothing in it ran


def test_the_start_menu_and_start_apps_can_be_listed(real_pc: System) -> None:
    shortcuts = apps.find_shortcuts(real_pc)
    assert all(app.target.lower().endswith(apps.SHORTCUT_TYPES) for app in shortcuts)
    start_apps = apps.find_start_apps(real_pc)  # empty when Get-StartApps is missing (some servers)
    assert all(app.target.startswith("shell:AppsFolder\\") for app in start_apps)


def test_open_windows_can_be_listed(real_pc: System) -> None:
    windows = apps.open_windows(real_pc)
    assert all(window.id > 0 and window.name for window in windows)


def test_the_volume_script_compiles(real_pc: System) -> None:
    printed = real_pc.powershell(controls.VOLUME_SCRIPT, {"NEON_VOLUME_ACTION": "check"}, timeout=120)
    assert printed.strip() == "ready"


def test_the_screenshot_script_loads(real_pc: System) -> None:
    printed = real_pc.powershell(controls.SCREENSHOT_SCRIPT, {"NEON_SCREENSHOT_ACTION": "check"}, timeout=120)
    assert printed.strip() == "ready"


def test_the_brightness_is_read_or_unsupported(real_pc: System) -> None:
    try:
        level = controls.current_brightness(real_pc)
    except PCError as exc:  # most desktops, monitors and virtual machines
        assert "can't change the brightness of this screen" in str(exc)
    else:
        assert 0 <= level <= 100


def test_the_battery_is_reported(real_pc: System) -> None:
    text = controls.battery_status(real_pc)
    assert text.startswith(("The battery is at", "This PC has no battery", "Windows doesn't know"))
