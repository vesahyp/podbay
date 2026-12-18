"""HAL remarks when something changed: a session finished and waits, asked a
question, stalled, came due, a quota window ran hot; and, at long intervals,
when the ship is quiet. Never at random, and only on screen: `remarks`
compares the last refresh with this one and returns the lines, app.py shows
them as toasts. `podbay config voice off` silences him.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import NamedTuple

from . import mood, opened, paused, voice
from .model import DUE, NEEDS_YOU, STALLED, WORKING, Session, is_head_jeeves

# A quota window at or past this is hot: HAL warns once per window.
QUOTA_HOT_PCT = 85.0
# The quiet-ship remark, at most this often, and only when nothing needs you.
QUIET_INTERVAL = timedelta(hours=2)
# A finish is announced only when it still holds at least this long later,
# on a later refresh. The count of running subagents rests partly on file
# times: a resumed agent can look finished for the seconds between the main
# turn's end and its next write, and a false finished event sends Head
# Jeeves to a session that is still working.
FINISH_HOLD = timedelta(seconds=10)
# A report whose agents then go quiet: no write to any transcript and no
# running background task for this long reads as finished. Without it a
# session that reported and then sat idle raised no further event, since
# an agent launch that is never notified keeps it WORKING for hours
# (clavesa-abac, 2026-11-21: last report at 14:26, then idle for hours).
REPORT_QUIET = timedelta(minutes=10)
# The waiting_on kinds that mean a dialog is open in the terminal (see
# sources.compute_waiting_on). Announced on the registry's word alone: both
# sessions that sat unannounced for hours on 2026-10-08 were at a
# permission dialog, with the transcript's newest record the tool call
# waiting for it, and HAL spoke only for a finished, unread turn.
DIALOG_KINDS = ("ask_user_question", "prompt", "permission")
# Voice setting values: on (toasts, the default) or off.
VOICE_ON, VOICE_OFF = "on", "off"

log = logging.getLogger(__name__)

# The turns already announced, kept across restarts. `make ship` restarts
# the screen, and the new process used to treat every unread finish as said
# before it looked: a session whose turn ended during the restart never got
# its finish event (podbay-fix-send-timeout, 2026-11-08, idle 30 minutes).
ANNOUNCED_PATH = Path.home() / ".local" / "state" / "podbay" / "hal-announced.json"


def load_announced(path: Path | None = None) -> dict[str, str] | None:
    """session id -> the turn's time (ISO) already announced. None when no
    file exists yet (the first run ever: everything counts as said)."""
    path = path or ANNOUNCED_PATH
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("announced file %s unreadable: %s", path, exc)
        return None
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else None


def save_announced(announced: dict[str, datetime], path: Path | None = None) -> None:
    path = path or ANNOUNCED_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".hal-", suffix=".json.tmp")
        with os.fdopen(fd, "w") as fh:
            json.dump({k: v.isoformat() for k, v in announced.items()}, fh)
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("announced file %s not written: %s", path, exc)


class Event(NamedTuple):
    """One session event for Head Jeeves. A routine one (a finish, an end)
    goes to him as plain text, which does not load his skill again; the
    others as a /head-jeeves command (voice.head_jeeves_event)."""

    name: str
    line: str
    routine: bool = False


@dataclass
class Memory:
    """What HAL already said, so a refresh every 3 s does not repeat it."""

    statuses: dict[str, str] = field(default_factory=dict)  # session id -> derived status
    seen: dict[str, Session] = field(default_factory=dict)  # session id -> the session as last seen
    hot_windows: set[str] = field(default_factory=set)  # "<account>:5H" etc. already warned
    heated: set[str] = field(default_factory=set)  # sessions whose prompts read heated last time
    newly_heated: list[str] = field(default_factory=list)  # ids that turned hot this refresh (for a checkup)
    # One Event for each session event this refresh: finished, question,
    # stalled, due, ended. What podbay forwards to Head Jeeves.
    events: list[Event] = field(default_factory=list)
    # session id -> when its finish was first seen, not yet announced (FINISH_HOLD)
    unconfirmed: dict[str, datetime] = field(default_factory=dict)
    # session id -> the main turn's end already announced as a report, a
    # finish or a question. One turn raises one event, whatever the status
    # reads on a later refresh: the running-agent count can flip, and a
    # status flip alone once announced the same turn as finished and then
    # as reported again (raide-build-3d-2, 2026-10-08).
    announced: dict[str, datetime] = field(default_factory=dict)
    # session id -> the reported turn already announced as finished because
    # its agents went quiet (REPORT_QUIET). One finish per report.
    quiet_said: dict[str, datetime] = field(default_factory=dict)
    # sessions whose report already went to Head Jeeves as an event. One per
    # session until it finishes or ends: each subagent report used to raise
    # one, and each loaded his skill for "line still right"
    # (jeeves-book-print, 2026-12-18).
    reported_sent: set[str] = field(default_factory=set)
    last_quiet_at: datetime | None = None
    restored: dict[str, str] | None = None  # load_announced() at the first refresh
    primed: bool = False  # the first refresh only sets the baseline


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # someone else's process: it exists
    return True


def remarks(memory: Memory, sessions: list[Session], limits: dict[str, dict], now: datetime) -> list[str]:
    """The lines HAL says this refresh, updating `memory` in place."""
    lines: list[str] = []
    memory.events = []
    current: dict[str, str] = {}
    # A session Head Jeeves paused finishes its step and then waits on
    # purpose: that is no finish and no stall to report.
    paused_ids = paused.ids()
    if not memory.primed:
        memory.restored = load_announced()
    before_announced = dict(memory.announced)
    attention = False
    unconfirmed: dict[str, datetime] = {}
    for s in sessions:
        if s.is_shell or is_head_jeeves(s):
            continue
        derived = s.derive_status(now)
        current[s.session_id] = derived
        if derived in (NEEDS_YOU, STALLED, DUE):
            attention = True
        previous = memory.statuses.get(s.session_id)
        first_seen = memory.unconfirmed.get(s.session_id) if previous == derived else None
        # A turn that ended while the session's agents still run is a
        # report (a step is live, the next one is delegated), not a finish:
        # the session reads as working until the agents are done.
        # The turn is keyed by the newest AGENT message, not by the newest
        # record: a task notification (a user record) moves main_turn_ts and
        # would announce the same message again (clavesa-hosted-ui-build,
        # 2026-11-15).
        agent_ts = s.main_agent_ts or s.main_turn_ts
        report = agent_ts if derived in (WORKING, STALLED) and s.turn_ended and s.subagents_running else None
        turn = s.main_agent_ts or s.main_turn_ts or s.last_turn_ts
        quiet = (report is not None and memory.quiet_said.get(s.session_id) != report
                 and now - s.activity_at >= REPORT_QUIET and not s.running_background_tasks(now))
        if not memory.primed or previous is None:
            if quiet:
                memory.quiet_said[s.session_id] = report  # the baseline: quiet before podbay looked
            unsaid = (
                not memory.primed and memory.restored is not None and previous is None and report is None
                and derived == NEEDS_YOU and s.unread and turn is not None and s.session_id not in paused_ids
                and (s.waiting_on or {}).get("kind") not in ("subagents_running", *DIALOG_KINDS)
                and memory.restored.get(s.session_id) != turn.isoformat()
            )
            if unsaid:
                # Finished while podbay was restarting: the last run never
                # saw it, so it is not said yet. Held like any finish.
                unconfirmed[s.session_id] = now
            elif turn is not None and (report is not None or (derived == NEEDS_YOU and s.unread)):
                memory.announced[s.session_id] = turn  # the baseline: said before podbay looked
            continue  # a session seen for the first time has no change to report
        line = None
        event_line = None
        kind = (s.waiting_on or {}).get("kind")
        said = turn is not None and memory.announced.get(s.session_id) == turn
        if report is not None and not said:
            memory.announced[s.session_id] = report
            if s.session_id not in paused_ids and (s.seen_at is None or report > s.seen_at):
                line = voice.hal_reported(s.title)
                if s.session_id not in memory.reported_sent:
                    memory.reported_sent.add(s.session_id)
                    event_line = voice.hal_reported_event(s.title)
        elif quiet:
            # Reported, then nothing for REPORT_QUIET: the agents are done or
            # lost, and the session waits. Announce it as a finish.
            memory.quiet_said[s.session_id] = report
            memory.reported_sent.discard(s.session_id)
            if s.session_id not in paused_ids:
                line = voice.hal_finished(s.title)
        elif previous == derived and first_seen is None:
            continue
        elif derived == NEEDS_YOU and kind in DIALOG_KINDS:
            # A dialog is open: the registry says so, the transcript does
            # not, since the tool call or question lands there only once it
            # is answered. Its newest record is still a tool call, so this
            # is no finished turn and `unread` says nothing about it.
            line = voice.hal_permission(s.title) if kind == "permission" else voice.hal_question(s.title)
        elif derived == NEEDS_YOU and s.unread:
            if kind == "subagents_running":
                continue  # the turn ended but its agents have not: nothing is finished yet
            if said:
                continue  # this turn was already announced, as a report or a finish
            if kind == "question_text":
                line = voice.hal_question(s.title)
                memory.announced[s.session_id] = turn
            elif s.session_id not in paused_ids:
                if first_seen is not None and now - first_seen >= FINISH_HOLD:
                    line = voice.hal_finished(s.title)
                    memory.reported_sent.discard(s.session_id)
                    memory.announced[s.session_id] = turn
                else:
                    unconfirmed[s.session_id] = first_seen or now
        elif derived == STALLED and s.session_id not in paused_ids:
            minutes = int((now - s.last_turn_ts).total_seconds() // 60) if s.last_turn_ts else 0
            line = voice.hal_stalled(s.title, minutes)
        elif derived == DUE:
            line = voice.hal_due(s.title)
        if line:
            lines.append(line)
            if line == voice.hal_reported(s.title):
                if event_line:
                    memory.events.append(Event(s.name, event_line, routine=True))
            else:
                memory.events.append(Event(s.name, line, routine=line == voice.hal_finished(s.title)))
    if memory.primed:
        # A session whose claude exited drops out of the registry; its
        # terminal goes back to being a shell. That is a finish too, and
        # the last thing it said is what the user wants to hear. A session
        # `podbay close` ended was closed on purpose: no event for it.
        ended = memory.statuses.keys() - current.keys()
        closed = opened.closed_ids() if ended else set()
        for session_id in ended - closed:
            gone = memory.seen.get(session_id)
            if gone is not None and (gone.last_prompt or gone.recap) and not pid_alive(gone.pid):
                line = voice.hal_ended(gone.title, gone.recap)
                lines.append(line)
                memory.events.append(Event(gone.name, line, routine=True))
                memory.reported_sent.discard(session_id)
    memory.statuses = current
    memory.unconfirmed = unconfirmed
    memory.announced = {k: v for k, v in memory.announced.items() if k in current}
    memory.quiet_said = {k: v for k, v in memory.quiet_said.items() if k in current}
    memory.reported_sent &= current.keys()
    if memory.announced != before_announced or memory.restored is None:
        save_announced(memory.announced)
    memory.seen = {s.session_id: s for s in sessions if s.session_id in current}

    # Head Jeeves' own thread is checked too, on the user's words in it
    # only: the user now talks to him, so that is where friction shows.
    heated_now = {s.session_id for s in sessions if not s.is_shell and mood.is_hot(
        mood.head_jeeves_user_prompts(s.recent_prompts) if is_head_jeeves(s) else s.recent_prompts)}
    memory.newly_heated = []
    if memory.primed:
        for s in sessions:
            if s.session_id in heated_now and s.session_id not in memory.heated:
                lines.append(voice.hal_heated(s.title))
                memory.newly_heated.append(s.session_id)
    memory.heated = heated_now

    for account, figures in sorted(limits.items()):
        for window, key in (("five_pct", "5H"), ("week_pct", "7D")):
            pct = figures.get(window)
            mark = f"{account}:{key}"
            if pct is None:
                continue
            if pct >= QUOTA_HOT_PCT:
                if memory.primed and mark not in memory.hot_windows:
                    lines.append(voice.hal_quota_hot(account, key, pct, len(limits) > 1))
                memory.hot_windows.add(mark)
            else:
                memory.hot_windows.discard(mark)  # the window reset: warn again next time

    if not memory.primed:
        memory.primed = True
        memory.last_quiet_at = now
        return []

    if not attention and not lines and current:
        if memory.last_quiet_at is None or now - memory.last_quiet_at >= QUIET_INTERVAL:
            memory.last_quiet_at = now
            lines.append(voice.hal_quiet())
    elif attention:
        memory.last_quiet_at = now  # the quiet clock restarts once there was something to do
    return lines

