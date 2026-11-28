"""Skills that control the PC: apps, websites, media, volume, lock and power.

Apps are opened from a fixed list (plus your own list in ``<data dir>/apps.json``),
so the model can never launch an arbitrary program. Shutting down, restarting and
sleeping always ask you first.

Add your own apps by creating ``data/apps.json``::

    {"apps": {"intellij": "C:\\\\Program Files\\\\JetBrains\\\\IntelliJ IDEA\\\\bin\\\\idea64.exe",
              "valorant": "C:\\\\Riot Games\\\\Riot Client\\\\RiotClientServices.exe"}}
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlsplit

from neon import system
from neon.skills.registry import SkillContext, SkillError, skill
from neon.storage import read_json

APPS_FILE = "apps.json"
SHUTDOWN_DELAY_SECONDS = 30

#: Spoken name -> what Windows should open (an exe on PATH/App Paths, or a URI).
BUILTIN_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
    "settings": "ms-settings:",
    "microsoft store": "ms-windows-store:",
    "camera": "microsoft.windows.camera:",
    "snipping tool": "ms-screenclip:",
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "vs code": "code",
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "discord": "discord:",
}
APP_ALIASES: dict[str, str] = {
    "calc": "calculator",
    "explorer": "file explorer",
    "files": "file explorer",
    "my files": "file explorer",
    "cmd": "command prompt",
    "windows terminal": "terminal",
    "google chrome": "chrome",
    "microsoft edge": "edge",
    "visual studio code": "vs code",
    "vscode": "vs code",
    "code": "vs code",
    "ms word": "word",
    "microsoft word": "word",
    "ms excel": "excel",
    "microsoft excel": "excel",
    "ppt": "powerpoint",
    "store": "microsoft store",
    "screenshot": "snipping tool",
    "windows settings": "settings",
}

#: Spoken site name -> URL.
KNOWN_SITES: dict[str, str] = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "instagram": "https://www.instagram.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "leetcode": "https://leetcode.com",
    "stack overflow": "https://stackoverflow.com",
    "wikipedia": "https://www.wikipedia.org",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in",
    "google drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com",
    "srm academia": "https://academia.srmist.edu.in",
}
SEARCH_URLS: dict[str, str] = {
    "google": "https://www.google.com/search?q={}",
    "youtube": "https://www.youtube.com/results?search_query={}",
    "github": "https://github.com/search?q={}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={}",
    "amazon": "https://www.amazon.in/s?k={}",
}

MEDIA_KEYS: dict[str, int] = {
    "play_pause": system.VK_MEDIA_PLAY_PAUSE,
    "next": system.VK_MEDIA_NEXT_TRACK,
    "previous": system.VK_MEDIA_PREV_TRACK,
    "stop": system.VK_MEDIA_STOP,
    "volume_up": system.VK_VOLUME_UP,
    "volume_down": system.VK_VOLUME_DOWN,
    "mute": system.VK_VOLUME_MUTE,
}

_FILLER = re.compile(r"^(?:the|my)\s+|\s+(?:app|application|program)$")


def normalize_name(name: str) -> str:
    text = re.sub(r"\s+", " ", name.strip().lower())
    previous = None
    while previous != text:
        previous = text
        text = _FILLER.sub("", text).strip()
    return text


def load_custom_apps(context: SkillContext) -> dict[str, str]:
    """Your own apps from ``<data dir>/apps.json`` (missing or broken file: none)."""
    data = read_json(Path(context.data_dir) / APPS_FILE, default={})
    raw = data.get("apps") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        normalize_name(key): value.strip()
        for key, value in raw.items()
        if isinstance(key, str) and isinstance(value, str) and value.strip()
    }


def resolve_app(name: str, context: SkillContext) -> tuple[str, str] | None:
    """(display name, target) for a spoken app name, or None if unknown."""
    wanted = normalize_name(name)
    custom = load_custom_apps(context)
    if wanted in custom:
        return wanted, custom[wanted]
    wanted = APP_ALIASES.get(wanted, wanted)
    if wanted in BUILTIN_APPS:
        return wanted, BUILTIN_APPS[wanted]
    return None


def known_app_names(context: SkillContext) -> list[str]:
    return sorted(set(BUILTIN_APPS) | set(load_custom_apps(context)))


@skill(
    name="open_app",
    description=(
        "Open an application on the user's Windows PC, for example notepad, calculator, "
        "chrome, vs code, spotify, file explorer, settings or task manager."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The app's name, e.g. 'vs code'."},
        },
        "required": ["name"],
    },
)
def open_app(name: str, context: SkillContext) -> str:
    found = resolve_app(name, context)
    if found is None:
        apps = ", ".join(known_app_names(context))
        raise SkillError(
            f"I don't know an app called '{name}'. Known apps: {apps}. The user can add more "
            f"in {Path(context.data_dir) / APPS_FILE}."
        )
    display, target = found
    try:
        system.launch(target)
    except system.NotSupported as exc:
        raise SkillError(str(exc)) from None
    except OSError as exc:
        raise SkillError(f"Windows could not open {display} ({exc}). Is it installed?") from None
    return f"Opened {display}."


@skill(
    name="open_website",
    description=(
        "Open a website in the user's browser, by name (youtube, gmail, github, "
        "srm academia, ...) or by address (example.com or a full https:// URL)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "site": {"type": "string", "description": "A site name or a web address."},
        },
        "required": ["site"],
    },
)
def open_website(site: str) -> str:
    url = site_to_url(site)
    if not system.open_url(url):
        raise SkillError(f"could not open a browser for {url}")
    return f"Opened {url} in the browser."


def site_to_url(site: str) -> str:
    text = site.strip()
    if not text:
        raise SkillError("the site is empty")
    known = KNOWN_SITES.get(normalize_name(text).removesuffix(".com").strip())
    if known:
        return known
    if "://" not in text:
        if " " in text or "." not in text:
            raise SkillError(
                f"'{site}' is not a web address; use browser_search to search for it instead"
            )
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise SkillError("only http and https web addresses can be opened")
    return text


@skill(
    name="browser_search",
    description=(
        "Search for something and show the results in the user's browser. Use site "
        "'youtube' to find or play videos and songs. The results open on screen; you "
        "cannot read them."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for."},
            "site": {
                "type": "string",
                "enum": sorted(SEARCH_URLS),
                "description": "Where to search (default google).",
            },
        },
        "required": ["query"],
    },
)
def browser_search(query: str, site: str = "google") -> str:
    query = query.strip()
    if not query:
        raise SkillError("the search query is empty")
    url = SEARCH_URLS[site].format(quote_plus(query))
    if not system.open_url(url):
        raise SkillError("could not open a browser")
    return f"Showing {site} results for '{query}' in the browser."


@skill(
    name="media_control",
    description=(
        "Control music, videos and the volume on the PC: play_pause, next, previous, "
        "stop, volume_up, volume_down or mute (mute toggles)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(MEDIA_KEYS)},
            "steps": {
                "type": "integer",
                "description": "For volume_up/volume_down: how many steps of 2% (1-25, default 5).",
            },
        },
        "required": ["action"],
    },
)
def media_control(action: str, steps: int = 5) -> str:
    times = 1
    if action in ("volume_up", "volume_down"):
        if not 1 <= steps <= 25:
            raise SkillError("steps must be between 1 and 25")
        times = steps
    try:
        system.press_key(MEDIA_KEYS[action], times)
    except system.NotSupported as exc:
        raise SkillError(str(exc)) from None
    if times > 1:
        direction = "up" if action == "volume_up" else "down"
        return f"Turned the volume {direction} by about {times * 2}%."
    return f"Done: {action.replace('_', ' ')}."


@skill(name="lock_pc", description="Lock the Windows PC (shows the sign-in screen).")
def lock_pc() -> str:
    try:
        system.lock_workstation()
    except system.NotSupported as exc:
        raise SkillError(str(exc)) from None
    return "Locked the PC."


def _power_question(arguments: dict[str, Any]) -> str:
    action = arguments.get("action", "shutdown")
    if action == "sleep":
        return "Put the PC to sleep now?"
    verb = "Restart" if action == "restart" else "Shut down"
    return f"{verb} the PC in {SHUTDOWN_DELAY_SECONDS} seconds?"


@skill(
    name="power_off",
    description=(
        "Shut down, restart or sleep the Windows PC. Shutdown and restart wait "
        f"{SHUTDOWN_DELAY_SECONDS} seconds and can be cancelled with cancel_shutdown. "
        "The user is asked to confirm automatically."
    ),
    parameters={
        "type": "object",
        "properties": {"action": {"type": "string", "enum": ["shutdown", "restart", "sleep"]}},
        "required": ["action"],
    },
    confirm=_power_question,
)
def power_off(action: str) -> str:
    try:
        system.require_windows("Power control")
        if action == "sleep":
            # May hibernate instead if hibernation is enabled on this PC.
            system.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return "Putting the PC to sleep."
        flag = "/r" if action == "restart" else "/s"
        system.run(["shutdown", flag, "/t", str(SHUTDOWN_DELAY_SECONDS)])
    except system.NotSupported as exc:
        raise SkillError(str(exc)) from None
    except OSError as exc:
        raise SkillError(f"Windows refused: {exc}") from None
    verb = "Restarting" if action == "restart" else "Shutting down"
    return (
        f"{verb} in {SHUTDOWN_DELAY_SECONDS} seconds. Say 'cancel shutdown' to stop it."
    )


@skill(name="cancel_shutdown", description="Cancel a shutdown or restart that is counting down.")
def cancel_shutdown() -> str:
    try:
        system.require_windows("Power control")
        system.run(["shutdown", "/a"])
    except system.NotSupported as exc:
        raise SkillError(str(exc)) from None
    except OSError:
        return "There was no shutdown or restart to cancel."
    return "Cancelled the shutdown."


@skill(
    name="system_status",
    description="Report the PC's battery level, whether it is charging, and free disk space.",
)
def system_status() -> str:
    parts = []
    power = system.battery()
    if power is None:
        parts.append("No battery (desktop or not available).")
    else:
        level = f"{power.percent}%" if power.percent is not None else "unknown level"
        charging = {True: ", plugged in", False: ", on battery", None: ""}[power.plugged_in]
        parts.append(f"Battery: {level}{charging}.")
    drive = system.home_drive()
    try:
        free, total = system.disk_usage(drive)
    except OSError:
        parts.append(f"Could not read disk space for {drive}.")
    else:
        parts.append(f"Disk {drive}: {free / 1e9:.0f} GB free of {total / 1e9:.0f} GB.")
    return " ".join(parts)
