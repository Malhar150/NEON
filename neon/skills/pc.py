"""Skills: control the Windows PC (apps, folders, websites, sound, the screen and power).

The work is done in ``neon/pc``; these functions describe each skill to the
model and pass its arguments on. Every skill only works on Windows and says so
plainly anywhere else. Closing an app, locking, shutting down, restarting and
signing out ask the user first, and do nothing without a yes.

Plain commands such as "open notepad" or "volume up" reach these skills
straight away, without the model (see ``neon/core/router.py``).
"""

from __future__ import annotations

from neon.pc import apps, controls, places, system
from neon.skills.registry import SkillContext, skill

_PERCENT = {"type": "integer", "description": "A percentage from 0 to 100."}


@skill(
    name="open_app",
    description=(
        "Open (start) an app or program on the user's Windows PC by its name, for example "
        "'notepad', 'file explorer', 'calculator', 'settings', 'chrome' or 'spotify'. "
        "Not for websites or folders."
    ),
    parameters={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "The app's name, as the user said it."}},
        "required": ["name"],
    },
    action=True,
)
def open_app(name: str) -> str:
    return apps.open_app(system.current(), name)


@skill(
    name="close_app",
    description=(
        "Close an open app on the user's Windows PC, for example 'notepad' or 'chrome'. "
        "The user is asked to confirm first, so do not ask them yourself."
    ),
    parameters={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "The app's name, as the user said it."}},
        "required": ["name"],
    },
    action=True,
)
def close_app(name: str, context: SkillContext) -> str:
    return apps.close_app(system.current(), name, context)


@skill(
    name="open_folder",
    description=(
        "Open a folder in File Explorer: downloads, documents, desktop, pictures, music, videos, "
        "screenshots or home, or a full path such as C:\\Users\\Name\\Projects."
    ),
    parameters={
        "type": "object",
        "properties": {"folder": {"type": "string", "description": "The folder's name or full path."}},
        "required": ["folder"],
    },
    action=True,
)
def open_folder(folder: str) -> str:
    return places.open_folder(system.current(), folder)


@skill(
    name="open_website",
    description=(
        "Open a website in the user's browser, by name (youtube, gmail, github, wikipedia) "
        "or by address (bbc.co.uk, https://example.com)."
    ),
    parameters={
        "type": "object",
        "properties": {"site": {"type": "string", "description": "The website's name or address."}},
        "required": ["site"],
    },
    action=True,
)
def open_website(site: str) -> str:
    return places.open_website(system.current(), site)


@skill(
    name="search_in_browser",
    description=(
        "Open Google or YouTube search results in the user's browser. Use site 'youtube' to find "
        "or play videos or music, for example 'play lofi beats on youtube'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for."},
            "site": {"type": "string", "enum": ["google", "youtube"], "description": "Where to search."},
        },
        "required": ["query"],
    },
    action=True,
)
def search_in_browser(query: str, site: str = "google") -> str:
    return places.search_in_browser(system.current(), query, site)


@skill(
    name="volume",
    description=(
        "Change the sound volume: turn it up or down (percent is how much, 10 if not given), "
        "set it to a percentage, or mute or unmute the sound."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(controls.VOLUME_ACTIONS)},
            "percent": _PERCENT,
        },
        "required": ["action"],
    },
    action=True,
)
def volume(action: str, percent: int | None = None) -> str:
    return controls.change_volume(system.current(), action, percent)


@skill(
    name="media_control",
    description="Control the music or video that is playing: play_pause, next, previous or stop.",
    parameters={
        "type": "object",
        "properties": {"action": {"type": "string", "enum": list(controls.MEDIA_ACTIONS)}},
        "required": ["action"],
    },
    action=True,
)
def media_control(action: str) -> str:
    return controls.press_media_key(system.current(), action)


@skill(
    name="brightness",
    description=(
        "Change the screen brightness: turn it up or down (percent is how much, 10 if not given) "
        "or set it to a percentage. Works on built-in laptop screens."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(controls.BRIGHTNESS_ACTIONS)},
            "percent": _PERCENT,
        },
        "required": ["action"],
    },
    action=True,
)
def brightness(action: str, percent: int | None = None) -> str:
    return controls.change_brightness(system.current(), action, percent)


@skill(
    name="take_screenshot",
    description="Take a screenshot of the whole screen and save it in Pictures\\Screenshots.",
    action=True,
)
def take_screenshot(context: SkillContext) -> str:
    return controls.take_screenshot(system.current(), context.data_dir)


@skill(
    name="battery_status",
    description="Get the battery level of the user's PC, and whether it is charging.",
)
def battery_status() -> str:
    return controls.battery_status(system.current())


@skill(
    name="power",
    description=(
        "Lock the computer, shut it down, restart it, or sign out of Windows. "
        "The user is asked to confirm first, so do not ask them yourself."
    ),
    parameters={
        "type": "object",
        "properties": {"action": {"type": "string", "enum": list(controls.POWER_ACTIONS)}},
        "required": ["action"],
    },
    action=True,
)
def power(action: str, context: SkillContext) -> str:
    return controls.power(system.current(), action, context)
