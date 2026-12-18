"""Hand steps that need the user at the Mac. Head Jeeves starts every
hand-step decision with "On the phone:" or "At the Mac:" (his skill). A
phone step is pushed; a Mac step is never pushed, because the user is
mostly away from the Mac and a push for it only waits. Its decision line
stays on the board, and podbay shows the list of Mac steps once, as a
toast in the screen and a macOS notification, when the Mac is next in
use: the HID idle time (keyboard, mouse) drops under IN_USE_SECONDS.

`podbay notify` refuses a text that starts with MAC_PREFIX.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

from .board import STATE_DIR, clean_line

log = logging.getLogger(__name__)

MAC_PREFIX = "At the Mac:"
PHONE_PREFIX = "On the phone:"
# The Mac counts as in use when a key or the mouse moved this recently.
IN_USE_SECONDS = 60
# The Mac steps already shown, by headlines key: shown once each.
SHOWN_PATH = STATE_DIR / "mac-steps-shown.json"
_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')


def is_mac_step(text: object) -> bool:
    return str(text or "").lstrip().lower().startswith(MAC_PREFIX.lower())


def pending(headlines: dict[str, dict]) -> list[tuple[str, str]]:
    """(key, text) of every open Mac step: a decision whose text starts
    with MAC_PREFIX, in the file's order."""
    return [(key, clean_line(entry["text"], 300)) for key, entry in headlines.items()
            if entry.get("kind") == "decision" and is_mac_step(entry.get("text"))]


def idle_seconds(run=subprocess.run) -> float | None:
    """Seconds since the last key press or mouse move, from IOKit's
    HIDIdleTime (nanoseconds). None when it cannot be read."""
    try:
        out = run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    match = _IDLE_RE.search(out.stdout or "")
    return int(match.group(1)) / 1e9 if match else None


def to_show(steps: list[tuple[str, str]], shown: set[str], idle: float | None) -> tuple[list[tuple[str, str]], set[str]]:
    """The steps to show now, and what `shown` becomes. Nothing is shown
    while the Mac is not in use (or its idle time is unknown); a step whose
    decision is gone drops out of `shown`."""
    keys = {key for key, _ in steps}
    shown = shown & keys
    if idle is None or idle >= IN_USE_SECONDS:
        return [], shown
    new = [(key, text) for key, text in steps if key not in shown]
    return new, shown | {key for key, _ in new}


def load_shown(path: Path | None = None) -> set[str]:
    try:
        data = json.loads((path or SHOWN_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(k) for k in data} if isinstance(data, list) else set()


def save_shown(shown: set[str], path: Path | None = None) -> None:
    path = path or SHOWN_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(shown)) + "\n", encoding="utf-8")
    tmp.replace(path)


def mac_notification(title: str, text: str, run=subprocess.run) -> bool:
    """One macOS notification. The text goes in as an argument, never into
    the script, so no quote in it can change what runs."""
    script = ("on run argv\n"
              "display notification (item 2 of argv) with title (item 1 of argv)\n"
              "end run")
    try:
        res = run(["osascript", "-e", script, title, text], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        log.warning("mac step notification failed to run", exc_info=True)
        return False
    return res.returncode == 0
