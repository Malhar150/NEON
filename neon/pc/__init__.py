"""PC control on Windows: apps, folders, websites, sound, the screen and power.

``system.py`` is the only place that talks to Windows; ``apps.py`` finds,
opens and closes apps, ``places.py`` opens folders and websites, and
``controls.py`` handles the volume, media keys, brightness, screenshots, the
battery and locking or shutting down. The skills the model sees are in
``neon/skills/pc.py``, and ``mock.py`` has a pretend Windows PC for the tests.
"""

from neon.pc.system import NOT_WINDOWS, PCError, System, current, require_yes, use

__all__ = ["NOT_WINDOWS", "PCError", "System", "current", "require_yes", "use"]
