"""Open folders in File Explorer, and websites and searches in the browser.

Folders are opened by name (Downloads, Documents, ...) through Windows' own
``shell:`` names, so they work even when a folder has been moved (for example
into OneDrive), or by full path. A path must be an existing folder on this
computer: Neon never opens files or network locations this way.

Websites are opened by name ("youtube") or address ("bbc.co.uk",
"https://example.com"). Only ``http`` and ``https`` addresses are opened.
Searches open Google or YouTube results for the words, in the browser.
"""

from __future__ import annotations

import os
import re
from urllib.parse import quote_plus, urlsplit

from neon.pc.system import PCError, System

#: Folder name -> (what to call it, the Windows shell name that opens it).
FOLDERS: dict[str, tuple[str, str]] = {
    "downloads": ("Downloads", "shell:Downloads"),
    "documents": ("Documents", "shell:Personal"),
    "desktop": ("Desktop", "shell:Desktop"),
    "pictures": ("Pictures", "shell:My Pictures"),
    "music": ("Music", "shell:My Music"),
    "videos": ("Videos", "shell:My Video"),
    "screenshots": ("Screenshots", "shell:Screenshots"),
    "home": ("your user folder", "shell:Profile"),
    "recycle bin": ("the Recycle Bin", "shell:RecycleBinFolder"),
}
FOLDER_ALIASES = {
    "download": "downloads",
    "document": "documents",
    "docs": "documents",
    "picture": "pictures",
    "images": "pictures",
    "video": "videos",
    "movies": "videos",
    "screenshot": "screenshots",
    "user": "home",
    "user folder": "home",
    "home folder": "home",
    "profile": "home",
    "trash": "recycle bin",
    "recycling bin": "recycle bin",
}

#: Website name -> (what to call it, its address). Only sites that are clearly
#: websites: "open spotify" or "open whatsapp" should open the app.
SITES: dict[str, tuple[str, str]] = {
    "youtube": ("YouTube", "https://www.youtube.com/"),
    "google": ("Google", "https://www.google.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "google maps": ("Google Maps", "https://www.google.com/maps"),
    "google drive": ("Google Drive", "https://drive.google.com/"),
    "google docs": ("Google Docs", "https://docs.google.com/"),
    "github": ("GitHub", "https://github.com/"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org/"),
    "reddit": ("Reddit", "https://www.reddit.com/"),
    "amazon": ("Amazon", "https://www.amazon.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/"),
    "twitter": ("X (Twitter)", "https://x.com/"),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com/"),
    "bing": ("Bing", "https://www.bing.com/"),
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/"),
}
SITE_ALIASES = {
    "you tube": "youtube",
    "yt": "youtube",
    "google mail": "gmail",
    "maps": "google maps",
    "wiki": "wikipedia",
    "stackoverflow": "stack overflow",
    "git hub": "github",
}

#: Search engines -> (what to call the results, the address the words are added to).
SEARCHES = {
    "google": ("Google", "https://www.google.com/search?q="),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query="),
}
MAX_URL_LENGTH = 2000

_DOMAIN = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?::\d{1,5})?(?:[/?#][^\s]*)?$", re.IGNORECASE
)
_SPOKEN_DOT = re.compile(r"\s+dot\s+", re.IGNORECASE)
_FOLDER_WORDS = re.compile(r"\b(?:my|the|folder|directory)\b", re.IGNORECASE)
_SITE_WORDS = re.compile(r"\b(?:the|website|web\s+site|site|home\s*page|page)\b", re.IGNORECASE)


# -- folders -----------------------------------------------------------------------------


def folder_key(name: str) -> str | None:
    """The known folder called ``name`` ("downloads", "my documents folder"), or None."""
    words = " ".join(_FOLDER_WORDS.sub(" ", name.lower()).split())
    words = FOLDER_ALIASES.get(words, words)
    return words if words in FOLDERS else None


def looks_like_path(text: str) -> bool:
    """True for C:\\..., ~\\..., %USERPROFILE%\\..., \\\\server\\... and /... (not a plain name)."""
    text = text.strip()
    return bool(re.match(r"^(?:[a-z]:[\\/]|~|%[^%]+%|[\\/])", text, re.IGNORECASE))


def open_folder(system: System, folder: str) -> str:
    """Open a known folder by name, or an existing folder by its full path."""
    system.require_windows()
    shown = folder.strip().strip('"').strip()
    if not shown:
        raise PCError("Which folder should I open? For example Downloads, Documents or Desktop.")
    key = folder_key(shown)
    if key is not None:
        label, target = FOLDERS[key]
        _start(system, target, label)
        return f"Opened {label}."

    path = expand_path(system, shown)
    if is_network_path(path):
        raise PCError("I only open folders on this computer, not network locations, so nothing was opened.")
    if not looks_like_path(shown) or not os.path.isabs(path):
        raise PCError(
            f"I don't know a folder called '{shown}'. Try Downloads, Documents, Desktop, Pictures, Music, "
            "Videos or Screenshots, or say the full path, like C:\\Users\\you\\Projects."
        )
    if not os.path.isdir(path):
        raise PCError(f"There's no folder at {path}, so nothing was opened.")
    _start(system, path, path, operation="explore")
    return f"Opened {path}."


def is_network_path(path: str) -> bool:
    """True for \\\\server\\share and every other spelling Windows reads that way (//, \\/, /\\)."""
    return len(path) >= 2 and path[0] in "\\/" and path[1] in "\\/"


def expand_path(system: System, text: str) -> str:
    """``~`` and ``%VARIABLES%`` filled in from the environment (nothing is run)."""
    path = text.strip()
    if path.startswith("~"):
        home = system.environ.get("USERPROFILE") or system.environ.get("HOME") or ""
        if home:
            path = home + path[1:]

    def variable(match: re.Match[str]) -> str:
        value = system.environ.get(match.group(1))
        return value if value is not None else match.group(0)

    return re.sub(r"%([A-Za-z_][A-Za-z0-9_()]*)%", variable, path)


# -- websites ----------------------------------------------------------------------------


def site_key(name: str) -> str | None:
    """The known website called ``name`` ("youtube", "the gmail website"), or None."""
    words = " ".join(_SITE_WORDS.sub(" ", name.lower()).split())
    words = SITE_ALIASES.get(words, words)
    return words if words in SITES else None


def looks_like_address(text: str) -> bool:
    """True for "bbc.co.uk", "www.example.com/page" or "https://...": an address, not a name."""
    text = _SPOKEN_DOT.sub(".", text.strip())
    return bool(re.match(r"^https?://", text, re.IGNORECASE) or _DOMAIN.match(text))


def website_address(site: str) -> tuple[str, str]:
    """(what to call it, its checked https address) for a website name or address."""
    shown = " ".join(site.split()).strip().rstrip(".")
    if not shown:
        raise PCError("Which website should I open? For example 'open youtube' or 'open bbc.co.uk'.")
    key = site_key(shown)
    if key is not None:
        return SITES[key]
    address = _SPOKEN_DOT.sub(".", shown)
    if not re.match(r"^[a-z][a-z0-9+.-]*://", address, re.IGNORECASE):
        if not _DOMAIN.match(address):
            raise PCError(
                f"I don't know the address of '{shown}', so nothing was opened. "
                "Say the address, for example 'open bbc.co.uk'."
            )
        address = "https://" + address
    address = check_address(address)
    host = (urlsplit(address).hostname or address).lower()
    return host.removeprefix("www."), address


def check_address(address: str) -> str:
    """``address`` if it is a plain http(s) web address; otherwise :class:`PCError`."""
    if len(address) > MAX_URL_LENGTH or re.search(r"[\s\x00-\x1f\x7f\"<>\\^`{|}]", address):
        raise PCError("That doesn't look like a web address I can open, so nothing was opened.")
    try:
        parts = urlsplit(address)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        raise PCError("That doesn't look like a web address I can open, so nothing was opened.") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise PCError("I only open web pages (http and https addresses), so nothing was opened.")
    if not host or not re.match(r"^[a-z0-9.-]+$", host, re.IGNORECASE) or parts.username or parts.password:
        raise PCError("That doesn't look like a web address I can open, so nothing was opened.")
    return address


def open_website(system: System, site: str) -> str:
    """Open a website (by name or address) in the default browser."""
    system.require_windows()
    label, address = website_address(site)
    _start(system, address, label)
    return f"Opened {label} in your browser."


def search_address(query: str, site: str = "google") -> tuple[str, str]:
    """(the name of the results, the address of a search for ``query``)."""
    words = " ".join(query.split())
    if not words:
        raise PCError("What should I search for?")
    engine = SEARCHES.get(site.strip().lower())
    if engine is None:
        raise PCError(f"I can search Google or YouTube, not '{site}'.")
    name, prefix = engine
    return name, prefix + quote_plus(words)


def search_in_browser(system: System, query: str, site: str = "google") -> str:
    """Open Google or YouTube results for ``query`` in the default browser."""
    system.require_windows()
    name, address = search_address(query, site)
    _start(system, check_address(address), f"{name} search")
    return f'Opened {name} results for "{" ".join(query.split())}" in your browser.'


def _start(system: System, target: str, label: str, operation: str | None = None) -> None:
    try:
        system.start(target, operation)
    except OSError as exc:
        reason = (exc.strerror or str(exc) or type(exc).__name__).strip().rstrip(".")
        raise PCError(f"Windows couldn't open {label} ({reason}).") from None
