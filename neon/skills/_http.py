"""Small helper for the skills that ask free web services for answers (no account or key).

Distances, Wikipedia facts and exchange rates all use :func:`get_json`. It
sends a proper User-Agent, gives up after a short time, and turns every network
problem into :class:`Unavailable`, so each skill can say one plain sentence
when the computer is offline. Tests replace :func:`get_json` (see
``tests/conftest.py``), so they never use the internet.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

TIMEOUT_SECONDS = 8.0
USER_AGENT = "NEON-assistant (https://github.com/Malhar150/NEON)"


class Unavailable(Exception):
    """The service could not be reached, or it sent something that is not JSON."""


class NotFound(Exception):
    """The service answered, but has nothing at that address (HTTP 404)."""


def get_json(url: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    """GET ``url`` and decode its JSON.

    Raises :class:`NotFound` for HTTP 404 and :class:`Unavailable` for any other problem.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotFound(url) from None
        raise Unavailable(f"HTTP {exc.code} from {url}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise Unavailable(str(exc)) from exc
