"""Find, open and close apps by name.

Opening looks in three places, in order:

1. a built-in list of the apps that come with Windows (File Explorer, Notepad,
   Calculator, Settings, ...), with the names people use for them;
2. the Start Menu shortcuts (for all users, and for this user), which covers
   most installed programs such as Chrome, Word or VLC;
3. the apps Windows lists with ``Get-StartApps``, which adds Store apps
   such as Spotify or WhatsApp; they open as ``shell:AppsFolder\\<AppID>``.

Names are matched loosely ("chrome" finds "Google Chrome", "spotfy" finds
"Spotify"). When nothing matches well, Neon says so and names the closest
apps it found, and nothing is opened.

Closing works on the apps that have a window open: Neon matches the name
against their program names, descriptions and window titles, asks the user
to confirm, and then asks the app to close (as clicking its X would), so an
app with unsaved work can still ask to save it. Neon never closes itself or
the terminal it runs in.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Iterator

from neon.pc.system import PCError, System, require_yes
from neon.skills.registry import SkillContext

log = logging.getLogger(__name__)

# Where an app was found.
BUILT_IN = "built-in"
SHORTCUT = "shortcut"
STORE = "store"

#: A name must match at least this well (0 to 1) to be opened.
ACCEPT_SCORE = 0.75
#: Names that match at least this well are offered as "closest matches".
CLOSE_SCORE = 0.4
MAX_SHORTCUTS = 5000
SHORTCUT_TYPES = (".lnk", ".appref-ms")
# Start Menu shortcuts that are not the app itself.
SKIP_SHORTCUTS = re.compile(
    r"\b(?:uninstall|uninstaller|readme|read me|help|documentation|manual|license|licence|"
    r"release notes|website|web site|what's new|support|faq|changelog)\b",
    re.IGNORECASE,
)
# Words that are not part of an app's name: "open the Notepad app".
FILLER_WORDS = frozenset({"the", "a", "an", "my", "app", "application", "program", "programme"})
_APP_ID = re.compile(r"^[^\x00-\x1f\"<>|*?]{1,400}$")


@dataclass(frozen=True)
class App:
    """An app Neon can open."""

    name: str
    #: What Windows opens: a program, a shell:/ms- address, a shortcut file, or shell:AppsFolder\<AppID>.
    target: str
    aliases: tuple[str, ...] = ()
    #: Where it was found: BUILT_IN, SHORTCUT or STORE.
    source: str = BUILT_IN
    #: Program names of its windows, for closing it (built-in apps only).
    processes: tuple[str, ...] = ()


BUILT_IN_APPS = (
    App(
        "File Explorer",
        "explorer.exe",
        ("explorer", "windows explorer", "file manager", "file browser", "files", "this pc", "my computer"),
        processes=("explorer",),
    ),
    App("Notepad", "notepad.exe", ("note pad",), processes=("notepad",)),
    App("Calculator", "calc.exe", ("calc",), processes=("calculatorapp", "calculator")),
    App("Paint", "mspaint.exe", ("ms paint", "mspaint"), processes=("mspaint",)),
    App(
        "Settings",
        "ms-settings:",
        ("windows settings", "pc settings", "system settings"),
        processes=("systemsettings",),
    ),
    App("Task Manager", "taskmgr.exe", ("taskmgr",), processes=("taskmgr",)),
    App("Command Prompt", "cmd.exe", ("cmd", "command line", "dos prompt"), processes=("cmd",)),
    App("PowerShell", "powershell.exe", ("windows powershell", "power shell"), processes=("powershell",)),
    App("Windows Terminal", "wt.exe", ("terminal",), processes=("windowsterminal",)),
    App("Control Panel", "control.exe", (), processes=()),
    App(
        "Snipping Tool",
        "SnippingTool.exe",
        ("snip", "snipping", "snip and sketch", "screen snip"),
        processes=("snippingtool",),
    ),
    App("Camera", "microsoft.windows.camera:", ("webcam", "windows camera"), processes=("windowscamera",)),
    App("Microsoft Store", "ms-windows-store:", ("store", "windows store", "app store"), processes=("winstore.app",)),
    App("Microsoft Edge", "msedge.exe", ("edge", "ms edge"), processes=("msedge",)),
    App("Photos", "ms-photos:", ("windows photos", "photo viewer"), processes=("photos",)),
    App("Clock", "ms-clock:", ("alarms", "alarm", "alarms and clock", "timer", "stopwatch"), processes=("time",)),
    App("Device Manager", "devmgmt.msc", (), processes=()),
)
FILE_EXPLORER = BUILT_IN_APPS[0]

START_APPS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    foreach ($app in Get-StartApps) {
        [Console]::Out.WriteLine([string]$app.Name + "`t" + [string]$app.AppID)
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

# The apps with a window open. Neon's own process and the ones that started it
# (the terminal it runs in) are marked, so they are never closed.
WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    $parents = @{}
    foreach ($process in Get-CimInstance -ClassName Win32_Process -Property ProcessId, ParentProcessId) {
        $parents[[int]$process.ProcessId] = [int]$process.ParentProcessId
    }
    $own = @{}
    $id = [int]$env:NEON_PID
    while ($id -gt 0 -and -not $own.ContainsKey($id)) {
        $own[$id] = $true
        $id = [int]$parents[$id]
    }
    $windows = @()
    foreach ($process in Get-Process) {
        if ($process.MainWindowHandle -eq [IntPtr]::Zero) { continue }
        $description = ''
        try { $description = [string]$process.Description } catch { }
        $windows += [pscustomobject]@{
            id = $process.Id
            name = $process.ProcessName
            title = $process.MainWindowTitle
            description = $description
            neon = $own.ContainsKey($process.Id)
        }
    }
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject @($windows) -Compress))
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

# Asks each window to close, as clicking its X would, and waits a little.
# Prints how many were asked and how many have closed.
CLOSE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    $asked = @()
    foreach ($text in $env:NEON_CLOSE_IDS.Split(',')) {
        $process = Get-Process -Id ([int]$text) -ErrorAction SilentlyContinue
        if ($process -and $process.CloseMainWindow()) { $asked += $process }
    }
    $closed = 0
    foreach ($process in $asked) {
        if ($process.WaitForExit(4000)) { $closed++ }
    }
    [Console]::Out.WriteLine([string]$asked.Count + ' ' + [string]$closed)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

# File Explorer windows belong to the process that also draws the taskbar, so
# they are closed one by one through the shell instead. "count" only counts them.
EXPLORER_WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    $count = 0
    foreach ($window in @((New-Object -ComObject Shell.Application).Windows())) {
        $program = [string]$window.FullName
        if ($program.EndsWith('\explorer.exe', [StringComparison]::OrdinalIgnoreCase)) {
            if ($env:NEON_EXPLORER_ACTION -eq 'close') { $window.Quit() }
            $count++
        }
    }
    [Console]::Out.WriteLine($count)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""


@dataclass(frozen=True)
class OpenWindow:
    """An app with a window open, as WINDOWS_SCRIPT reports it."""

    id: int
    name: str
    title: str = ""
    description: str = ""
    #: Neon itself, or the terminal it runs in: never closed.
    neon: bool = False

    @property
    def label(self) -> str:
        """What to call it: "Google Chrome" rather than "chrome"."""
        return self.description.strip() or self.name


# -- names -----------------------------------------------------------------------------


def clean_name(text: str) -> str:
    """A name in a form that compares well: lower case, no punctuation or filler words."""
    text = text.lower().replace("\u2019", "'").replace("&", " and ")
    text = re.sub(r"\.exe\b", " ", text)
    text = re.sub(r"[^\w+#']+", " ", text).replace("'", "")
    return " ".join(word for word in text.split() if word not in FILLER_WORDS)


def match_score(query: str, name: str) -> float:
    """How well ``name`` matches what the user said, from 0 (not at all) to 1 (exactly)."""
    wanted, candidate = clean_name(query), clean_name(name)
    if not wanted or not candidate:
        return 0.0
    if wanted == candidate:
        return 1.0
    if wanted.replace(" ", "") == candidate.replace(" ", ""):
        return 0.95  # "note pad" and "Notepad"
    wanted_words, candidate_words = wanted.split(), candidate.split()
    if all(word in candidate_words for word in wanted_words):
        return max(0.8, 0.9 - 0.02 * (len(candidate_words) - len(wanted_words)))  # "chrome": "Google Chrome"
    if all(word in wanted_words for word in candidate_words):
        return 0.85 - 0.03 * (len(wanted_words) - len(candidate_words))  # "sound settings": "Settings"
    if len(wanted) >= 3 and candidate.startswith(wanted):
        return 0.8
    return 0.85 * difflib.SequenceMatcher(None, wanted, candidate).ratio()


def built_in_app(name: str) -> App | None:
    """The built-in app called ``name`` (or one of its other names)."""
    wanted = clean_name(name)
    if not wanted:
        return None
    for app in BUILT_IN_APPS:
        for other in (app.name, *app.aliases):
            known = clean_name(other)
            if wanted == known or wanted.replace(" ", "") == known.replace(" ", ""):
                return app
    return None


def best_match(name: str, apps: Iterable[App]) -> tuple[App | None, float]:
    """The app whose name (or another name) matches best, with its score."""
    best: App | None = None
    best_score = 0.0
    for app in apps:
        score = max(match_score(name, other) for other in (app.name, *app.aliases))
        # On a tie, prefer the shorter name ("Word" over "Word 2016 Help").
        if score > best_score or (score == best_score and best is not None and len(app.name) < len(best.name)):
            best, best_score = app, score
    return best, best_score


def closest_names(name: str, names: Iterable[str], limit: int = 3) -> list[str]:
    """Up to ``limit`` names that look most like ``name`` (for "did you mean")."""
    scored: dict[str, tuple[float, str]] = {}
    for other in names:
        key = other.casefold()
        score = match_score(name, other)
        if score >= CLOSE_SCORE and (key not in scored or score > scored[key][0]):
            scored[key] = (score, other)
    ranked = sorted(scored.values(), key=lambda item: (-item[0], item[1].casefold()))
    return [other for _, other in ranked[:limit]]


# -- where apps are found ----------------------------------------------------------------


def start_menu_folders(system: System) -> list[Path]:
    """The Start Menu "Programs" folders: for all users, then for this user."""
    folders = []
    for variable in ("ProgramData", "APPDATA"):
        base = system.environ.get(variable)
        if base:
            folders.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return folders


def find_shortcuts(system: System) -> list[App]:
    """The app shortcuts in the Start Menu (not uninstallers, help files or websites)."""
    apps: list[App] = []
    for folder in start_menu_folders(system):
        if not folder.is_dir():
            continue
        for directory, _, files in os.walk(folder):
            for file_name in sorted(files):
                stem, extension = os.path.splitext(file_name)
                if extension.lower() not in SHORTCUT_TYPES or SKIP_SHORTCUTS.search(stem) or not stem.strip():
                    continue
                apps.append(App(stem.strip(), str(Path(directory) / file_name), source=SHORTCUT))
                if len(apps) >= MAX_SHORTCUTS:
                    return apps
    return apps


def find_start_apps(system: System) -> list[App]:
    """The apps Windows lists in Start (Get-StartApps), including Store apps. Empty if that fails."""
    try:
        output = system.powershell(START_APPS_SCRIPT)
    except PCError as exc:
        log.warning("Could not list the Start apps: %s", exc)
        return []
    apps = []
    for line in output.splitlines():
        name, separator, app_id = line.partition("\t")
        name, app_id = name.strip(), app_id.strip()
        if separator and name and _APP_ID.match(app_id):
            apps.append(App(name, f"shell:AppsFolder\\{app_id}", source=STORE))
    return apps


# -- opening ---------------------------------------------------------------------------


def matching_apps(system: System, name: str, seen: list[str] | None = None) -> Iterator[App]:
    """The apps called ``name``, best first, looking only as far as needed.

    First the built-in app, then the best Start Menu shortcut, then the best
    app from ``Get-StartApps``; each only when it matches well enough. Only
    looks: nothing is opened. The names of every app looked at are added to
    ``seen``, for the "closest matches" when nothing fits.
    """
    seen = seen if seen is not None else []
    seen.extend(app.name for app in BUILT_IN_APPS)
    app = built_in_app(name)
    if app is not None:
        # File Explorer by its full path, so a program called explorer.exe elsewhere is never picked.
        yield replace(app, target=system.windows_program("explorer.exe")) if app is FILE_EXPLORER else app
    for find in (find_shortcuts, find_start_apps):
        apps = find(system)
        seen.extend(app.name for app in apps)
        found, score = best_match(name, apps)
        if found is not None and score >= ACCEPT_SCORE:
            yield found


def find_app(system: System, name: str) -> App:
    """The app that "open ``name``" would open, without opening it.

    Raises :class:`PCError` (with the closest names) when there is none.
    """
    system.require_windows()
    shown = _app_name(name, "open")
    seen: list[str] = []
    for app in matching_apps(system, shown, seen):
        return app
    raise _no_app(shown, seen)


def open_app(system: System, name: str) -> str:
    """Open the app called ``name``. Raises :class:`PCError` (with the closest names) when there is none."""
    system.require_windows()
    shown = _app_name(name, "open")
    tried: list[str] = []
    seen: list[str] = []
    for app in matching_apps(system, shown, seen):
        opened = _launch(system, app, app.target, tried)
        if opened:
            return opened
    if tried:
        raise PCError(f"Windows couldn't open {tried[0]}, so nothing was opened.")
    raise _no_app(shown, seen)


def _app_name(name: str, verb: str) -> str:
    """The name as the user said it, tidied up; :class:`PCError` when there is no name at all."""
    shown = " ".join(name.split()).strip(" .")
    if not clean_name(shown):
        raise PCError(f"Which app should I {verb}? Say its name, for example '{verb} notepad'.")
    return shown


def _no_app(shown: str, seen: list[str]) -> PCError:
    message = f"I couldn't find an app called '{shown}' on this PC, so nothing was opened."
    closest = closest_names(shown, seen)
    if closest:
        message += " The closest matches are: " + ", ".join(closest) + "."
    return PCError(message)


def _launch(system: System, app: App, target: str, tried: list[str]) -> str | None:
    """Open ``app``; on failure note it in ``tried`` and return None (so the next place is tried)."""
    try:
        system.start(target)
    except OSError as exc:
        log.warning("Could not open %s (%s): %s", app.name, target, exc)
        tried.append(f"{app.name} ({_reason(exc)})")
        return None
    return f"Opened {app.name}."


def _reason(exc: OSError) -> str:
    return (exc.strerror or str(exc) or type(exc).__name__).strip().rstrip(".")


# -- closing ---------------------------------------------------------------------------


def open_windows(system: System) -> list[OpenWindow]:
    """The apps with a window open right now."""
    try:
        output = system.powershell(WINDOWS_SCRIPT, {"NEON_PID": str(system.pid)})
    except PCError as exc:
        raise PCError(f"Windows didn't say which apps are open ({exc}), so nothing was closed.") from None
    try:
        data = json.loads(output.strip() or "[]")
    except ValueError:
        log.warning("Unexpected list of windows: %r", output[:500])
        raise PCError("Windows didn't say which apps are open, so nothing was closed.") from None
    if isinstance(data, dict):
        data = [data]
    windows = []
    for item in data if isinstance(data, list) else []:
        window = _window(item)
        if window is not None:
            windows.append(window)
    return windows


def _window(item: Any) -> OpenWindow | None:
    if not isinstance(item, dict):
        return None
    process_id = item.get("id")
    name = item.get("name")
    if isinstance(process_id, bool) or not isinstance(process_id, int) or process_id <= 0:
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    return OpenWindow(
        id=process_id,
        name=name.strip(),
        title=str(item.get("title") or "").strip(),
        description=str(item.get("description") or "").strip(),
        neon=item.get("neon") is True,
    )


def window_score(name: str, window: OpenWindow, app: App | None = None) -> float:
    """How well an open window matches the app the user named."""
    if app is not None and window.name.casefold() in app.processes:
        return 1.0
    names = [name] if app is None else [name, app.name, *app.aliases]
    score = max(max(match_score(wanted, window.name), match_score(wanted, window.description)) for wanted in names)
    if score < ACCEPT_SCORE:
        # The window title: "notes.txt - Notepad", "YouTube - Google Chrome".
        title_words = clean_name(window.title).split()
        wanted_words = clean_name(name).split()
        if wanted_words and all(word in title_words for word in wanted_words):
            score = max(score, ACCEPT_SCORE)
    return score


def close_app(system: System, name: str, context: SkillContext | None) -> str:
    """Close the open app called ``name``, after the user said yes."""
    system.require_windows()
    shown = _app_name(name, "close")
    app = built_in_app(shown)
    if app is FILE_EXPLORER:
        return _close_file_explorer(system, context)

    windows = open_windows(system)
    scored = [(window_score(shown, window, app), window) for window in windows]
    scored = [(score, window) for score, window in scored if score >= ACCEPT_SCORE]
    if not scored:
        labels = sorted({window.label for window in windows if not window.neon}, key=str.casefold)
        message = f"No open app matches '{shown}', so nothing was closed."
        if labels:
            message += " Open apps: " + ", ".join(labels[:8]) + "."
        raise PCError(message)
    best_score = max(score for score, _ in scored)
    best = next(window for score, window in scored if score == best_score)
    if best.neon:
        raise PCError(f"I can't close {best.label}: NEON is running in it. Close it yourself when you're done.")
    targets = [window for window in windows if window.name.casefold() == best.name.casefold() and not window.neon]
    label = app.name if app is not None else best.label
    count = len(targets)
    question = f"Close {label}?" if count == 1 else f"Close {label} ({count} windows)?"
    require_yes(context, question, f"close {label}")

    ids = ",".join(str(window.id) for window in targets)
    try:
        output = system.powershell(CLOSE_SCRIPT, {"NEON_CLOSE_IDS": ids})
    except PCError as exc:
        raise PCError(f"Windows couldn't close {label} ({exc}).") from None
    asked, closed = _two_numbers(output)
    if asked == 0:
        raise PCError(f"{label} didn't respond to being closed, so it's still open.")
    if closed >= asked:
        return f"Closed {label}."
    return f"Asked {label} to close. It's still open, probably asking whether to save your work."


def _close_file_explorer(system: System, context: SkillContext | None) -> str:
    try:
        count = _first_number(system.powershell(EXPLORER_WINDOWS_SCRIPT, {"NEON_EXPLORER_ACTION": "count"}))
    except PCError as exc:
        raise PCError(
            f"Windows didn't say which File Explorer windows are open ({exc}), so nothing was closed."
        ) from None
    if count == 0:
        raise PCError("No File Explorer windows are open, so there was nothing to close.")
    windows = "the File Explorer window" if count == 1 else f"all {count} File Explorer windows"
    require_yes(context, f"Close {windows}?", f"close {windows}")
    try:
        closed = _first_number(system.powershell(EXPLORER_WINDOWS_SCRIPT, {"NEON_EXPLORER_ACTION": "close"}))
    except PCError as exc:
        raise PCError(f"Windows couldn't close File Explorer ({exc}).") from None
    return "Closed File Explorer." if closed else "No File Explorer windows were open any more."


def _two_numbers(output: str) -> tuple[int, int]:
    parts = output.split()
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        log.warning("Unexpected answer from the close script: %r", output[:200])
        return 0, 0


def _first_number(output: str) -> int:
    try:
        return int(output.split()[0])
    except (IndexError, ValueError):
        log.warning("Unexpected answer from the File Explorer script: %r", output[:200])
        return 0

