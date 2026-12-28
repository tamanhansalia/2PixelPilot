"""What 2PixelPilot.app itself is missing, for `pixelpilot doctor`.

`pixelpilot doctor` runs in a terminal, and macOS gives that terminal its own
permissions. After an install done by an AI agent, the grants often end up
on the terminal while 2PixelPilot.app has none, and the app "does not take
input". The app records its own grants in
~/Library/Application Support/2PixelPilot/readiness.json (written by
PixelPilotCore/InputReadiness.swift at launch and on each request: no keys, no
request text). This module reads that file and words the fixes for the app,
not for the terminal.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

STATUS_FILE = Path("Library/Application Support/2PixelPilot/readiness.json")
APP_PLACES = (Path("/Applications/2PixelPilot.app"), Path("Applications/2PixelPilot.app"))
SETTINGS = "System Settings > Privacy & Security"
DEVICE_CONTROL_PAGE = "Device Control and Data Access"


def mac_version() -> tuple[int, int] | None:
    """(major, minor) of this macOS, None elsewhere or when unknown."""
    if sys.platform != "darwin":
        return None
    import platform

    parts = platform.mac_ver()[0].split(".")
    try:
        return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None


def opens_device_control(mac: tuple[int, int] | None) -> bool:
    """On macOS 27.0 to 27.2 there is no Privacy & Security > Accessibility
    row: the switch is under Device Control and Data Access (public #1582,
    #1595)."""
    return mac is not None and mac[0] == 27 and mac[1] < 3


def status_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / STATUS_FILE


def installed_app(home: Path | None = None) -> Path | None:
    """2PixelPilot.app in /Applications or ~/Applications, else None."""
    home = home or Path.home()
    for place in APP_PLACES:
        path = place if place.is_absolute() else home / place
        if path.is_dir():
            return path
    return None


def read_status(path: Path) -> dict | None:
    """The app's last check, or None when missing or not readable as one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    needed = {"checked_at": str, "screen_recording": bool, "accessibility": bool, "microphone": str}
    if any(not isinstance(data.get(k), t) for k, t in needed.items()):
        return None
    return data


def _age(checked_at: str, now: float) -> str:
    try:
        then = datetime.fromisoformat(checked_at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return "at an unknown time"
    s = max(0, int(now - then))
    if s < 90:
        return "just now"
    if s < 90 * 60:
        return f"{round(s / 60)} min ago"
    if s < 36 * 3600:
        return f"{round(s / 3600)} h ago"
    return f"{round(s / 86400)} days ago"


MIC_WORDS = {
    "allowed": "ok",
    "not-asked": "not asked yet (asked when you first hold the talk key)",
    "denied": "DENIED",
    "restricted": "restricted",
}


def report(
    status: dict | None, app: Path | None, now: float | None = None, mac: tuple[int, int] | None = None
) -> tuple[list[str], list[str]]:
    """(lines to print, fixes) for 2PixelPilot.app's own permissions. `mac` is
    the macOS (major, minor) that picks the Settings page; None means this
    Mac's own."""
    now = time.time() if now is None else now
    if status is None:
        if app is None:
            return ["2PixelPilot.app: not found in /Applications or ~/Applications (CLI only)."], []
        return [f"2PixelPilot.app at {app}: no check recorded yet."], [
            "Open 2PixelPilot.app once (open -a 2PixelPilot) so it records its own permissions, then run pixelpilot doctor again. "
            "The permissions listed at the top belong to this terminal, not to 2PixelPilot.app."
        ]
    where = status.get("app_path") or (str(app) if app else "2PixelPilot.app")
    # Match InputReadiness.screenRecordingWorks: a recent real frame
    # proves capture works even if macOS preflight still says no.
    recording = status["screen_recording"] or status.get("screen_frames_seen") is True
    lines = [f"2PixelPilot.app's own permissions (recorded by the app {_age(status['checked_at'], now)}, {where}):"]
    lines.append(f"  {'Screen Recording':<17} {'ok' if recording else 'MISSING'}")
    lines.append(f"  {'Accessibility':<17} {'ok' if status['accessibility'] else 'MISSING'}")
    lines.append(f"  {'Microphone':<17} {MIC_WORDS.get(status['microphone'], status['microphone'])}")
    talk = status.get("talk_shortcut_problem")
    lines.append(f"  {'Talk shortcut':<17} {'ok' if not talk else 'NOT WORKING: ' + str(talk)}")

    fixes = []
    tail = "turn on 2PixelPilot (not this terminal), then quit and reopen 2PixelPilot."
    if not recording:
        fixes.append(
            "2PixelPilot.app cannot see the screen: Screen Recording is off for 2PixelPilot. Open "
            f"{SETTINGS} > Screen & System Audio Recording, {tail}"
        )
    if not status["accessibility"]:
        page = (
            DEVICE_CONTROL_PAGE
            if opens_device_control(mac or mac_version())
            else "Accessibility (on macOS 27.3 and later: System & App Protection Override)"
        )
        fixes.append(
            "2PixelPilot.app cannot read or use other apps, so no screen is sent and nothing is clicked or typed: "
            f"Accessibility is off for 2PixelPilot. Open {SETTINGS} > {page}, {tail} "
            "Already on? Remove 2PixelPilot with - and add this copy with +."
        )
    if status["microphone"] == "denied":
        fixes.append(
            f"2PixelPilot.app cannot hear you: the microphone is off for 2PixelPilot. Open {SETTINGS} > Microphone and "
            "turn on 2PixelPilot, or type your request instead."
        )
    if talk:
        fixes.append(
            f"2PixelPilot.app's talk shortcut does not work: {talk} Pick another in 2PixelPilot > Settings > Shortcuts."
        )
    return lines, fixes


def check(home: Path | None = None, now: float | None = None) -> tuple[list[str], list[str], bool]:
    """(lines, fixes, the app is installed or has recorded a check)."""
    app = installed_app(home)
    status = read_status(status_path(home))
    lines, fixes = report(status, app, now)
    return lines, fixes, app is not None or status is not None
