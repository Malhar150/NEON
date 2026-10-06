"""The volume, media keys, screen brightness, screenshots, the battery, and power.

* **Volume up and down, and the media keys** press the same keys as a keyboard's
  media keys (through ``keybd_event``), so they work with any player.
* **Setting the volume, mute and unmute** use Windows' audio settings directly
  (Core Audio, through a small PowerShell script), so Neon knows the result.
* **Brightness** uses WMI, which only built-in laptop screens support; Neon
  says so plainly on a screen that doesn't.
* **Screenshots** are saved as PNG files in Pictures\\Screenshots.
* **The battery** is read with ``GetSystemPowerStatus``.
* **Lock, shut down, restart and sign out** ask the user first, every time.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from neon.pc.system import PCError, System, require_yes
from neon.skills.registry import SkillContext

log = logging.getLogger(__name__)

# Virtual key codes.
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3

#: How much one press of a volume key changes the volume, in percent.
VOLUME_KEY_STEP = 2
#: How much "volume up" or "brightness down" changes things when no amount is given.
DEFAULT_STEP = 10

VOLUME_ACTIONS = ("up", "down", "set", "mute", "unmute")
MEDIA_ACTIONS = ("play_pause", "next", "previous", "stop")
BRIGHTNESS_ACTIONS = ("up", "down", "set")
POWER_ACTIONS = ("lock", "shutdown", "restart", "sign_out")

MEDIA_KEYS = {
    "play_pause": (VK_MEDIA_PLAY_PAUSE, "Pressed play/pause."),
    "next": (VK_MEDIA_NEXT_TRACK, "Pressed next track."),
    "previous": (VK_MEDIA_PREV_TRACK, "Pressed previous track."),
    "stop": (VK_MEDIA_STOP, "Pressed stop."),
}

# The default speaker's volume, through Core Audio. The C# part is compiled by
# PowerShell; NEON_VOLUME_ACTION is set, mute, unmute, or check (which only
# compiles it: the Windows smoke test uses that). Prints "<level> <muted>".
VOLUME_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace NeonPc {
    [Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioEndpointVolume {
        int RegisterControlChangeNotify();
        int UnregisterControlChangeNotify();
        int GetChannelCount();
        int SetMasterVolumeLevel();
        int SetMasterVolumeLevelScalar(float level, Guid eventContext);
        int GetMasterVolumeLevel();
        int GetMasterVolumeLevelScalar(out float level);
        int SetChannelVolumeLevel();
        int SetChannelVolumeLevelScalar();
        int GetChannelVolumeLevel();
        int GetChannelVolumeLevelScalar();
        int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, Guid eventContext);
        int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
    }
    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice {
        int Activate(ref Guid id, int context, IntPtr parameters, out IAudioEndpointVolume endpoint);
    }
    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator {
        int EnumAudioEndpoints();
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
    }
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class MMDeviceEnumerator { }
    public static class Speakers {
        static IAudioEndpointVolume Endpoint() {
            // The default speakers (eRender, eMultimedia), activated in any context (CLSCTX_ALL).
            var enumerator = new MMDeviceEnumerator() as IMMDeviceEnumerator;
            IMMDevice device = null;
            Marshal.ThrowExceptionForHR(enumerator.GetDefaultAudioEndpoint(0, 1, out device));
            Guid id = typeof(IAudioEndpointVolume).GUID;
            IAudioEndpointVolume endpoint = null;
            Marshal.ThrowExceptionForHR(device.Activate(ref id, 23, IntPtr.Zero, out endpoint));
            return endpoint;
        }
        public static int Level {
            get {
                float level;
                Marshal.ThrowExceptionForHR(Endpoint().GetMasterVolumeLevelScalar(out level));
                return (int)Math.Round(level * 100);
            }
            set { Marshal.ThrowExceptionForHR(Endpoint().SetMasterVolumeLevelScalar(value / 100f, Guid.Empty)); }
        }
        public static bool Muted {
            get {
                bool muted;
                Marshal.ThrowExceptionForHR(Endpoint().GetMute(out muted));
                return muted;
            }
            set { Marshal.ThrowExceptionForHR(Endpoint().SetMute(value, Guid.Empty)); }
        }
    }
}
'@
    $action = $env:NEON_VOLUME_ACTION
    if ($action -eq 'check') {
        [Console]::Out.WriteLine('ready')
        exit 0
    } elseif ($action -eq 'set') {
        [NeonPc.Speakers]::Level = [int]$env:NEON_VOLUME_LEVEL
        [NeonPc.Speakers]::Muted = $false
    } elseif ($action -eq 'mute') {
        [NeonPc.Speakers]::Muted = $true
    } elseif ($action -eq 'unmute') {
        [NeonPc.Speakers]::Muted = $false
    } else {
        throw "Unknown volume action: $action"
    }
    [Console]::Out.WriteLine([string][NeonPc.Speakers]::Level + ' ' + [string][NeonPc.Speakers]::Muted)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

# The built-in screen's brightness, through WMI. NEON_BRIGHTNESS_ACTION is get
# or set (to NEON_BRIGHTNESS_LEVEL). Prints "<before> <after>", or "unsupported"
# when the screen can't be controlled this way (most separate monitors).
BRIGHTNESS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    try {
        $screen = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1
        $methods = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1
    } catch {
        $screen = $null
    }
    if (-not $screen -or -not $methods) {
        [Console]::Out.WriteLine('unsupported')
        exit 0
    }
    $before = [int]$screen.CurrentBrightness
    $after = $before
    if ($env:NEON_BRIGHTNESS_ACTION -eq 'set') {
        $after = [int]$env:NEON_BRIGHTNESS_LEVEL
        Invoke-CimMethod -InputObject $methods -MethodName WmiSetBrightness -Arguments @{ Timeout = [uint32]1; Brightness = [byte]$after } | Out-Null
    }
    [Console]::Out.WriteLine([string]$before + ' ' + [string]$after)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""

# Saves the whole screen (every monitor) as a PNG. NEON_SCREENSHOT_NAME is the
# file name; it goes in Pictures\Screenshots, or NEON_SCREENSHOT_FALLBACK if
# that folder can't be used. "check" only loads what it needs. Prints the file's path.
SCREENSHOT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    Add-Type -Namespace NeonPc -Name Display -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
    if ($env:NEON_SCREENSHOT_ACTION -eq 'check') {
        [Console]::Out.WriteLine('ready')
        exit 0
    }
    [void][NeonPc.Display]::SetProcessDPIAware()
    $folder = $null
    try {
        $pictures = [Environment]::GetFolderPath('MyPictures')
        if ($pictures) {
            $folder = Join-Path $pictures 'Screenshots'
            [void][System.IO.Directory]::CreateDirectory($folder)
        }
    } catch {
        $folder = $null
    }
    if (-not $folder) {
        $folder = $env:NEON_SCREENSHOT_FALLBACK
        [void][System.IO.Directory]::CreateDirectory($folder)
    }
    $path = Join-Path $folder $env:NEON_SCREENSHOT_NAME
    $bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bitmap = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
    try {
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.CopyFromScreen($bounds.Left, $bounds.Top, 0, 0, $bitmap.Size)
        } finally {
            $graphics.Dispose()
        }
        $bitmap.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        $bitmap.Dispose()
    }
    [Console]::Out.WriteLine($path)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""


def now() -> datetime:
    """The current local time (for screenshot names). Tests replace this function."""
    return datetime.now()


# -- volume and media --------------------------------------------------------------------


def change_volume(system: System, action: str, percent: int | None = None) -> str:
    """Turn the volume up or down, set it, or mute or unmute the sound."""
    system.require_windows()
    action = action.strip().lower()
    if action in ("up", "down"):
        step = _percent(percent, DEFAULT_STEP, "volume step", minimum=1)
        presses = max(1, round(step / VOLUME_KEY_STEP))
        system.press_key(VK_VOLUME_UP if action == "up" else VK_VOLUME_DOWN, presses)
        return f"Turned the volume {action} by about {presses * VOLUME_KEY_STEP}%."
    if action not in VOLUME_ACTIONS:
        raise PCError(f"I can turn the volume up or down, set it, mute or unmute it, not '{action}'.")
    values = {"NEON_VOLUME_ACTION": action}
    if action == "set":
        if percent is None:
            raise PCError("What should I set the volume to? Say a number from 0 to 100.")
        values["NEON_VOLUME_LEVEL"] = str(_percent(percent, 0, "volume"))
    try:
        output = system.powershell(VOLUME_SCRIPT, values)
    except PCError as exc:
        raise PCError(f"Windows couldn't change the volume ({exc}).") from None
    level, muted = _volume_state(output)
    if action == "mute":
        return "Muted the sound."
    if action == "unmute":
        return f"Unmuted the sound. The volume is at {level}%." if level is not None else "Unmuted the sound."
    shown = level if level is not None else values["NEON_VOLUME_LEVEL"]
    return f"Set the volume to {shown}%." + (" The sound is still muted." if muted else "")


def _volume_state(output: str) -> tuple[int | None, bool]:
    parts = output.split()
    try:
        return int(parts[0]), parts[1].lower() == "true"
    except (IndexError, ValueError):
        log.warning("Unexpected answer from the volume script: %r", output[:200])
        return None, False


def press_media_key(system: System, action: str) -> str:
    """Play/pause, next, previous or stop, like a keyboard's media keys."""
    system.require_windows()
    found = MEDIA_KEYS.get(action.strip().lower())
    if found is None:
        raise PCError(f"I can press play/pause, next, previous or stop, not '{action}'.")
    key, done = found
    system.press_key(key)
    return done


# -- brightness --------------------------------------------------------------------------


def change_brightness(system: System, action: str, percent: int | None = None) -> str:
    """Turn the screen brightness up or down, or set it."""
    system.require_windows()
    action = action.strip().lower()
    if action not in BRIGHTNESS_ACTIONS:
        raise PCError(f"I can turn the brightness up or down or set it, not '{action}'.")
    if action == "set" and percent is None:
        raise PCError("What should I set the brightness to? Say a number from 0 to 100.")
    target = _percent(percent, DEFAULT_STEP, "brightness", minimum=0 if action == "set" else 1)
    current = current_brightness(system)
    if action == "up":
        target = min(100, current + target)
    elif action == "down":
        target = max(0, current - target)
    after = _brightness(system, {"NEON_BRIGHTNESS_ACTION": "set", "NEON_BRIGHTNESS_LEVEL": str(target)})[1]
    return f"Set the screen brightness to {after}%."


def current_brightness(system: System) -> int:
    """The built-in screen's brightness in percent (nothing is changed)."""
    system.require_windows()
    return _brightness(system, {"NEON_BRIGHTNESS_ACTION": "get"})[0]


def _brightness(system: System, values: dict[str, str]) -> tuple[int, int]:
    try:
        output = system.powershell(BRIGHTNESS_SCRIPT, values)
    except PCError as exc:
        raise PCError(f"Windows couldn't change the brightness ({exc}).") from None
    if output.strip() == "unsupported":
        raise PCError(
            "Windows can't change the brightness of this screen. It works for built-in laptop screens; "
            "for a separate monitor, use the buttons on the monitor."
        )
    parts = output.split()
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        log.warning("Unexpected answer from the brightness script: %r", output[:200])
        raise PCError("Windows didn't say what the brightness is, so it may not have changed.") from None


# -- screenshots and the battery -----------------------------------------------------------


def take_screenshot(system: System, data_dir: Path) -> str:
    """Save the whole screen as a PNG in Pictures\\Screenshots (or the data folder)."""
    system.require_windows()
    name = f"Screenshot {now():%Y-%m-%d %H%M%S}.png"
    values = {"NEON_SCREENSHOT_NAME": name, "NEON_SCREENSHOT_FALLBACK": str(Path(data_dir) / "screenshots")}
    try:
        output = system.powershell(SCREENSHOT_SCRIPT, values)
    except PCError as exc:
        raise PCError(f"Windows couldn't take a screenshot ({exc}).") from None
    path = output.strip().splitlines()[-1].strip() if output.strip() else ""
    if not path:
        raise PCError("Windows didn't say where the screenshot was saved, so it may not have been taken.")
    return f"Took a screenshot and saved it as {path}"


def battery_status(system: System) -> str:
    """The battery level, and whether it is charging."""
    system.require_windows()
    status = system.power_status()
    percent = status.BatteryLifePercent
    flags = status.BatteryFlag
    if flags & 128 or (flags == 255 and percent == 255):
        return "This PC has no battery: it runs on mains power."
    if percent == 255:
        return "Windows doesn't know the battery level right now."
    if flags & 8:
        state = "charging"
    elif status.ACLineStatus == 1:
        state = "plugged in"
    else:
        state = "on battery"
        seconds = status.BatteryLifeTime
        if 0 < seconds < 0xFFFFFFFF:
            hours, minutes = divmod(round(seconds / 60), 60)
            left = f"{hours} h {minutes} min" if hours else f"{minutes} min"
            state += f", about {left} left"
    return f"The battery is at {percent}%, {state}."


# -- lock, shut down, restart, sign out ---------------------------------------------------------

POWER = {
    # action: (the question, what is done, the shutdown.exe arguments)
    "shutdown": (
        "Shut down the computer now? Apps with unsaved work will ask you to save first.",
        "shut down the computer",
        ("/s", "/t", "0"),
    ),
    "restart": (
        "Restart the computer now? Apps with unsaved work will ask you to save first.",
        "restart the computer",
        ("/r", "/t", "0"),
    ),
    "sign_out": (
        "Sign out of Windows now? Apps with unsaved work will ask you to save first.",
        "sign you out",
        ("/l",),
    ),
}
POWER_DONE = {
    "shutdown": "Shutting down the computer now.",
    "restart": "Restarting the computer now.",
    "sign_out": "Signing you out of Windows now.",
}


def power(system: System, action: str, context: SkillContext | None) -> str:
    """Lock the computer, shut it down, restart it or sign out, after the user said yes."""
    system.require_windows()
    action = action.strip().lower()
    if action == "lock":
        require_yes(context, "Lock the computer now?", "lock the computer")
        if not system.lock():
            raise PCError("Windows didn't lock the computer.")
        return "Locked the computer."
    found = POWER.get(action)
    if found is None:
        raise PCError(f"I can lock, shut down, restart or sign out, not '{action}'.")
    question, task, arguments = found
    require_yes(context, question, task)
    completed = system.run([system.windows_program("System32", "shutdown.exe"), *arguments])
    if completed.returncode != 0:
        detail = " ".join((completed.stderr or completed.stdout or "").split())[:200]
        raise PCError(f"Windows didn't {task} ({detail or f'exit code {completed.returncode}'}).")
    return POWER_DONE[action]


def _percent(value: int | None, default: int, what: str, *, minimum: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 100:
        raise PCError(f"The {what} must be a whole number from {minimum} to 100.")
    return value
