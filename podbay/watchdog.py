"""`podbay watchdog`: start the screen again when it is not running.

Head Jeeves lives only while a screen runs: the screen starts him and
feeds him. On 2026-12-13 at 02:28:37 one command in another session,
`pkill -f "src/quotecheck.ts" -n`, ended both the screen and Head Jeeves.
macOS pkill stops reading options at the first pattern, so `-n` became a
second pattern, which matched every command line with "-n" in it: the
screen after a self-update restart (`podbay --no-splash`) and Head Jeeves
(`claude -n head-jeeves`). Nothing started the screen again for 47 minutes.

A launchd job on the main Mac (podbay-watchdog, in the home repo)
runs this every minute. It opens an iTerm2 window with the screen when all
of these hold:

  - `podbay config head-jeeves` is on (it is on only on the main Mac);
  - no screen process runs (a `ps` that fails counts as "unknown": no start);
  - the last screen did not end by a quit in the screen itself (q). A quit
    is on purpose and stays; a signal, a crash or a closed tab is not;
  - no start by the watchdog in the last START_GAP, so a screen that dies
    at once does not open a window every minute.

The first start of a down period pushes one line to the phone with the
last exit reason from podbay.log. Later starts in the same period push
nothing; the period ends when a screen is seen running."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from . import config, iterm, logs, notify, selfupdate, sources

log = logging.getLogger(__name__)

STATE_PATH = Path.home() / ".local" / "state" / "podbay" / "watchdog.json"
PODBAY_BIN = Path.home() / ".local" / "bin" / "podbay"
START_GAP = timedelta(minutes=5)

_EXIT_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+ podbay\.app: exit (.+)$")


def screen_running(timeout: float = 5.0) -> bool | None:
    """Whether a podbay screen process runs; None when `ps` failed."""
    try:
        result = subprocess.run(["ps", "-ax", "-o", "command="], capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    return any(sources._is_screen_command(line) for line in result.stdout.splitlines())


def last_exit(path: Path = logs.LOG_PATH) -> tuple[str, str] | None:
    """(time, reason) of the last screen exit in the log, e.g.
    ("2026-12-13 02:28:37", "signal=SIGTERM"); None when there is none."""
    found = None
    for candidate in (path.with_name(path.name + ".1"), path):
        try:
            lines = candidate.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = _EXIT_LINE.match(line)
            if match:
                found = (match.group(1), match.group(2))
    return found


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data) + "\n")
        tmp.replace(path)
    except OSError:
        log.warning("watchdog: could not write %s", path)


def start_screen() -> bool:
    """Open a new iTerm2 window that runs the screen."""
    opened = iterm.open_window_with_tty(str(PODBAY_BIN))
    return opened is not None


def push_text(exit_info: tuple[str, str] | None) -> str:
    if exit_info is None:
        return "podbay was not running. The watchdog started it again, and Head Jeeves starts with it."
    when, reason = exit_info
    return f"podbay was not running: it ended at {when[11:16]} ({reason}). The watchdog started it again, and Head Jeeves starts with it."


def check(
    now: datetime | None = None,
    state_path: Path = STATE_PATH,
    screen_path: Path = selfupdate.SCREEN_PATH,
    log_path: Path = logs.LOG_PATH,
    running=screen_running,
    start=start_screen,
    send=notify.send,
) -> str:
    """One look. Returns what it did, in one word, for the log and tests:
    off, unknown, running, quit, waiting, started or failed."""
    now = now or datetime.now()
    if not config.head_jeeves_on():
        return "off"
    up = running()
    if up is None:
        return "unknown"
    state = _read(state_path)
    if up:
        if state:
            _write(state_path, {})
        return "running"
    if _read(screen_path).get("quit_at"):
        return "quit"
    last = state.get("started_at")
    if last:
        try:
            if now - datetime.fromisoformat(last) < START_GAP:
                return "waiting"
        except ValueError:
            pass
    ok = start()
    first = not state.get("down_since")
    state = {"down_since": state.get("down_since") or now.isoformat(timespec="seconds"), "started_at": now.isoformat(timespec="seconds")}
    _write(state_path, state)
    exit_info = last_exit(log_path)
    log.warning("watchdog: no screen running (last exit %s); start %s", exit_info, "ok" if ok else "failed")
    if first:
        text = push_text(exit_info) if ok else "podbay is not running and the watchdog could not open an iTerm2 window for it. Head Jeeves is down until podbay starts."
        send(text)
    return "started" if ok else "failed"


def main() -> int:
    result = check()
    if result not in ("off", "running"):
        log.info("watchdog: %s", result)
    print(result)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
