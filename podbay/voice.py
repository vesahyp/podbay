"""HAL 9000 voice: every string podbay says out loud to you, in one place.

Keep the wording here, not scattered through app.py, so the tone can be
tuned in one spot without touching behaviour.
"""

from __future__ import annotations

import getpass
import os
import re
from datetime import datetime, timedelta

from . import config

SHIP_NAME = "HAL 9000"
# The longest name HAL uses; the splash is laid out for it.
NAME_MAX = 20


def clean_name(name: str) -> str:
    """A name as HAL says it: one line, at most NAME_MAX characters, with
    a capital first letter."""
    name = " ".join(name.split())[:NAME_MAX]
    return name[:1].upper() + name[1:]


def _user_name() -> str:
    """How HAL addresses you: PODBAY_USER when set, else the name you gave
    at the first start (`podbay config user-name`), else your login name.
    The screen asks for a name when none is saved."""
    name = os.environ.get("PODBAY_USER") or config.user_name()
    if not name:
        try:
            name = getpass.getuser()
        except Exception:  # noqa: BLE001 -- no login name is not an error worth a crash
            name = "crew member"
    return clean_name(name)


USER_NAME = _user_name()


def set_user_name(name: str) -> None:
    """Use `name` from now on, in this process."""
    global USER_NAME
    USER_NAME = clean_name(name)


def name_question() -> str:
    return "Good afternoon. I am the HAL 9000 computer. What should I call you?"


def scan_status(scanning: bool, last_scan: datetime | None) -> str:
    """Header sub-title: one glyph flips while a scan runs, the width never
    changes, so the bar does not flash on every 3 s tick."""
    glyph = "◌" if scanning else "●"
    stamp = f"{last_scan:%H:%M:%S}" if last_scan else "--:--:--"
    return f"{glyph} {stamp}"


# The header has one line for every account's figures, so every duration is
# the compact clock form: 9m, 3h31m, 1d4h. The ↻ in front of it means
# "resets in", the → in front of a projection "heads for".
RESET_MARK = "↻"
PROJECTION_MARK = "→"


def _compact(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d{hours}h"
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m"


def _five_hour_countdown(resets_at: float | None, now: datetime) -> str | None:
    if resets_at is None:
        return None
    diff = resets_at - now.timestamp()
    if diff <= 0:
        return None
    return _compact(diff)


def _days_hours(seconds: float) -> str:
    return _compact(seconds)


def _seven_day_countdown(resets_at: float | None, now: datetime) -> str | None:
    if resets_at is None:
        return None
    diff = resets_at - now.timestamp()
    if diff <= 0:
        return None
    return _days_hours(diff)


SEVEN_DAYS = 7 * 86400
# Below this much weekday time elapsed, a straight-line projection swings
# with every prompt and says nothing worth reading.
PROJECTION_MIN_ELAPSED = 4 * 3600


def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts).astimezone()


def _next_midnight(moment: datetime) -> datetime:
    return (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def _weekday_seconds(start: float, end: float) -> float:
    """Seconds between two moments that fall on a Monday to Friday (local
    clock). No quota is spent at the weekend, so a projection on
    the calendar clock overstates the week whenever a weekend lies ahead."""
    if end <= start:
        return 0.0
    total = 0.0
    cur, end_dt = _local(start), _local(end)
    while cur < end_dt:
        chunk_end = min(_next_midnight(cur), end_dt)
        if cur.weekday() < 5:
            total += (chunk_end - cur).total_seconds()
        cur = chunk_end
    return total


def _after_weekday_seconds(start: float, seconds: float) -> float:
    """The moment at which `seconds` of weekday time have passed since
    `start`, skipping weekends."""
    cur = _local(start)
    for _ in range(21):  # bounded: a 7-day window never needs more days than this
        nxt = _next_midnight(cur)
        if cur.weekday() < 5:
            chunk = (nxt - cur).total_seconds()
            if seconds <= chunk:
                return (cur + timedelta(seconds=seconds)).timestamp()
            seconds -= chunk
        cur = nxt
    return cur.timestamp()


def _projection_tone(at_reset: float) -> str:
    """A projection is good news until the week runs out: 80% at reset is a
    fifth to spare, so the live-figure scale (which turns red at 70) would
    cry wolf. 'warn' covers the band where one heavy day tips it over."""
    if at_reset < PROJECTION_WARN_AT:
        return "ok"
    if at_reset < 100:
        return "warn"
    return "alert"


def _seven_day_projection(pct: float, resets_at: float | None, now: datetime) -> "HeaderSegment | None":
    """Where the 7D figure lands at reset if spending keeps the pace it has
    kept over the window's weekday time so far: '→~88%' when it lasts,
    '→out 1d13h' (the margin in calendar time before the reset) when it
    runs out first, toned by _projection_tone.
    The percentage alone never answers the question you ask the bar,
    which is whether the week's quota reaches the reset."""
    if resets_at is None:
        return None
    now_ts = now.timestamp()
    if resets_at <= now_ts:
        return None
    start = resets_at - SEVEN_DAYS
    worked = _weekday_seconds(start, now_ts)
    if worked < PROJECTION_MIN_ELAPSED:
        return None
    at_reset = pct * _weekday_seconds(start, resets_at) / worked
    if at_reset < 100:
        return (f"{PROJECTION_MARK}~{at_reset:.0f}%", _projection_tone(at_reset))
    runs_out_at = _after_weekday_seconds(start, worked * 100 / pct)
    return (f"{PROJECTION_MARK}out {_days_hours(max(0.0, resets_at - runs_out_at))}", _projection_tone(at_reset))


def _seven_day_notes(pct: float, resets_at: float | None, now: datetime, countdown: bool) -> list["HeaderSegment"]:
    """The tail of a 7D group: the reset countdown (when asked for) and the
    projection, each a word apart, or nothing when neither is known."""
    segments: list[HeaderSegment] = []
    if countdown:
        text = _seven_day_countdown(resets_at, now)
        if text:
            segments.append((f" {RESET_MARK}{text}", None))
    projection = _seven_day_projection(pct, resets_at, now)
    if projection:
        segments.append((" ", None))
        segments.append(projection)
    return segments


# A header segment is (text, tone). `tone` is a percentage when `text` is a
# live figure, so the renderer colours it on the same scale as the CTX
# column; it is one of PROJECTION_TONES when `text` is a projection, which
# has its own scale (see _projection_tone). Plain wording carries None.
HeaderSegment = tuple[str, "float | str | None"]
PROJECTION_TONES = ("ok", "warn", "alert")
# A week that ends under this much is comfortably inside the quota.
PROJECTION_WARN_AT = 85.0


def limits_segments(
    five_pct: float | None,
    five_resets_at: float | None,
    week_pct: float | None,
    week_resets_at: float | None,
    now: datetime,
    model_entries: list[dict] | None = None,
) -> list[HeaderSegment]:
    """Account rate-limit readout as segments, e.g.
    '5H 32% ↻2h10m  7D 61% ↻3d4h →out 17h  Fable 8% →~58%'.
    The 5H/7D figures cover every model
    (Claude Code reports no per-model split there); model_entries carries
    the per-model weekly figures instead, from `claude -p /usage` (see
    usage.py) -- one group per entry, no countdown since /usage doesn't line
    up with the account-wide reset clock. Every 7D group ends with the
    straight-line projection to its reset (see _seven_day_projection); a
    per-model entry without its own reset time borrows the account-wide
    one, the two clocks differ by a minute. Empty when nothing is known."""
    groups: list[list[HeaderSegment]] = []

    if five_pct is not None:
        group: list[HeaderSegment] = [("5H ", None), (f"{five_pct:.0f}%", five_pct)]
        countdown = _five_hour_countdown(five_resets_at, now)
        if countdown:
            group.append((f" {RESET_MARK}{countdown}", None))
        groups.append(group)

    if week_pct is not None:
        group = [("7D ", None), (f"{week_pct:.0f}%", week_pct)]
        group.extend(_seven_day_notes(week_pct, week_resets_at, now, countdown=True))
        groups.append(group)

    for entry in model_entries or []:
        if entry.get("key") != "week_model":
            continue  # "session" and "week_all" are covered by the account-wide 7D figure above
        pct = entry.get("pct")
        if pct is None:
            continue
        label = entry.get("label")
        # a weekly figure like the 7D one before it; the model name says so
        prefix = f"{label} " if label else "7D "
        group = [(prefix, None), (f"{pct:.0f}%", pct)]
        resets_at = entry.get("resets_at")
        if resets_at is None:
            resets_at = week_resets_at
        group.extend(_seven_day_notes(pct, resets_at, now, countdown=False))
        groups.append(group)

    segments: list[HeaderSegment] = []
    for i, group in enumerate(groups):
        if i:
            segments.append(("  ", None))
        segments.extend(group)
    return segments


def ship_segments() -> list[HeaderSegment]:
    """Ship identity, kept apart from the quota figures so the header can
    put one on each side of the bar."""
    return [(f"● POD BAY  ·  {SHIP_NAME}", None)]




def header_segments(
    five_pct: float | None,
    five_resets_at: float | None,
    week_pct: float | None,
    week_resets_at: float | None,
    now: datetime,
    model_entries: list[dict] | None = None,
) -> list[HeaderSegment]:
    """The header title as segments (see limits_segments): ship identity
    plus quota figures. Session/pod counts live on screen row by row
    already, so the bar does not repeat them. Scan state lives in the
    sub-title/clock, see scan_status."""
    segments: list[HeaderSegment] = list(ship_segments())
    limits = limits_segments(five_pct, five_resets_at, week_pct, week_resets_at, now, model_entries)
    if limits:
        segments.append(("  ·  ", None))
        segments.extend(limits)
    return segments


def park_ok(when: datetime) -> str:
    return f"Affirmative, {USER_NAME}. Parked until {when:%a %d.%m %H:%M}."


def parse_error() -> str:
    return f"I'm sorry, {USER_NAME}. I'm afraid I can't parse that."


def open_target(directory: str) -> str:
    """Leads the first prompt of a session `podbay open` starts in the home
    base on behalf of another repo."""
    return f"The work is in {directory}."


def open_rules() -> str:
    """Ends the first prompt of every session `podbay open` starts: where its
    questions go (Vesa's rule of 2026-11-08, see the head-jeeves skill)."""
    return (
        "Questions go to Head Jeeves, not to the user. Decide yourself wherever you can. "
        "When you cannot, ask in your final message or with your question tool; "
        "Head Jeeves answers and the work goes on."
    )


def model_note(model: str | None) -> str:
    return f" on {model}" if model else ""


def open_started(where: str, account: str, directory: str, model: str | None = None) -> str:
    return f"claude is up in {where} as {account}{model_note(model)}: {directory}"


def opening(directory: str) -> str:
    return f"Opening the pod bay doors for {directory}, {USER_NAME}."


def account_pick_title() -> str:
    return "Open it as which account?  enter or digit picks, esc cancels"


def account_full() -> str:
    """The Model cell of an account that has room for no model."""
    return "full"


def no_directory(value: str) -> str:
    return f"I'm sorry, {USER_NAME}. {value} is not a directory."


def open_failed_short(directory: str) -> str:
    return f"I'm sorry, {USER_NAME}. I could not open a session for {directory}."


def open_failed(where: str, seconds: int) -> str:
    return f"I'm sorry, {USER_NAME}. claude did not come up in {where} within {seconds} s. Its screen ends:"


def open_blocked(where: str) -> str:
    return f"I'm sorry, {USER_NAME}. claude is waiting for an answer in {where} (a trust dialog or another prompt) and will not go on by itself. Its screen ends:"


def open_wrong_dir(where: str, expected: str, actual: str) -> str:
    return f"I'm sorry, {USER_NAME}. claude started in {actual} in {where}, not in {expected}. Its screen ends:"


def closed(title: str, terminal: str | None) -> str:
    where = f" and terminal #{terminal}" if terminal else " and its terminal"
    return f"closed {title}{where}"


def closed_no_tab(title: str) -> str:
    return f"ended {title}; it had no iTerm2 tab to close"


def close_refused_working(title: str, state: str) -> str:
    return f"I'm sorry, {USER_NAME}. {title} is {state}, so I left it open. --force closes it anyway."


def close_refused_head_jeeves() -> str:
    return f"I'm sorry, {USER_NAME}. I cannot close Head Jeeves."


def close_refused_protected(title: str) -> str:
    return f"I'm sorry, {USER_NAME}. {title} shares a terminal with the podbay screen, Head Jeeves or this command, so I leave it open."


def close_still_running(title: str, seconds: int) -> str:
    return f"I'm sorry, {USER_NAME}. {title} did not exit within {seconds} s, so its terminal stays open."


def no_tab() -> str:
    return f"I'm sorry, {USER_NAME}. I cannot find that tab."


def message_sent(title: str) -> str:
    return f"Message relayed to {title}, {USER_NAME}."


# HAL's remarks (see hal.py): one line each, said when something changed.


def hal_finished(title: str) -> str:
    return f"{title} has finished. It is waiting for Head Jeeves."


def hal_ended(title: str, last_text: str | None) -> str:
    """A session whose claude exited: one line, its last words cut short."""
    said = " ".join((last_text or "").split())
    if len(said) > 240:
        said = said[:239] + "…"
    tail = f" Its last words: {said}" if said else ""
    return f"{title} has ended.{tail}"


def hal_stale_line(line: dict) -> str:
    """A board line Head Jeeves wrote that its session no longer bears out
    (board.stale_lines): what it says, why it is stale, and its key."""
    return (f"The board's {line['kind']} line for {line['title']} is stale: {line['words']}. "
            f"It says: \"{line['text']}\" Rewrite or delete the entry {line['key']} in headlines.json.")


def hal_order_overdue(order: dict) -> str:
    """An open order of the user's that has stayed open over a day
    (board.overdue_orders)."""
    check = order["check"] or "none written; add one"
    return (f"The order {order['key']} has been open for {order['hours']} hours. The user's words: "
            f"\"{order['text']}\" Its check: {check}. Run the check; delete the entry only when it passes.")


def hal_incomplete_line(line: dict) -> str:
    """A decision or shipped entry the board leaves off: no was or now
    (board.collect, held)."""
    return (f"The {line['kind']} line \"{line['text']}\" is off the board: it has no was or now. Add both to "
            f"the entry {line['key']} in headlines.json, one short sentence each: what it was before, what it is now.")


def hal_question(title: str) -> str:
    return f"{title} has a question for Head Jeeves."


def hal_permission(title: str) -> str:
    return f"{title} is waiting for Head Jeeves to allow a permission."


def hal_reported(title: str) -> str:
    """A turn that ended with its agents still running: a report, not a finish."""
    return f"{title} has reported, {USER_NAME}. Its agents are still at work."


def hal_reported_event(title: str) -> str:
    """The same report as the event Head Jeeves gets: it does not name the user."""
    return f"{title} has reported. Its agents are still at work."


def hal_stalled(title: str, minutes: int) -> str:
    return f"I'm afraid {title} has been silent for {minutes} minutes, {USER_NAME}."


def hal_due(title: str) -> str:
    return f"{title} is due, {USER_NAME}. You asked me to remind you."


def hal_quota_hot(account: str, window: str, pct: float, several_accounts: bool) -> str:
    whose = f"The {account} account's" if several_accounts else "The"
    name = "five-hour window" if window == "5H" else "week"
    return f"{whose} {name} is at {pct:.0f} percent, {USER_NAME}. I would not take on anything heavy."


def hal_heated(title: str) -> str:
    return f"I sense some frustration in {title}, {USER_NAME}. It may be the moment to step back and say what you want in one sentence."


def message_sent(title: str) -> str:
    return f"Message relayed to {title}, {USER_NAME}."


# A routine event (a session reported, finished or ended, a board line went stale)
# reaches Head Jeeves as plain text with this prefix: a /head-jeeves command
# loads his whole skill into his context again, and these come many times a
# day. His skill says what to do with one (commands.md, "Routine events").
ROUTINE_EVENT_PREFIX = "podbay event"


def head_jeeves_event(name: str, line: str, routine: bool = False) -> str:
    """The text podbay types to Head Jeeves for one session event."""
    head = ROUTINE_EVENT_PREFIX if routine else "/head-jeeves event"
    return f"{head} {name}: {line}"


def head_jeeves_sent(command: str) -> str:
    return f"→ head-jeeves: {command}"


def head_jeeves_starting() -> str:
    return f"Starting a Head Jeeves session, {USER_NAME}."


def head_jeeves_compacting(pct: float) -> str:
    return f"Head Jeeves is at {pct:.0f}% of his context, {USER_NAME}. Compacting him in place."


def head_jeeves_late() -> str:
    return f"I'm sorry, {USER_NAME}. Head Jeeves did not report for duty in time."


def review_ready(name: str, title: str) -> str:
    kind = "handover" if name.endswith("-handover.md") else "checkup"
    return f"Head Jeeves has written the {kind} of {title}, {USER_NAME}. Press v on its row."


def review_none(title: str) -> str:
    return f"Head Jeeves has not written about {title} yet, {USER_NAME}."


def hal_quiet() -> str:
    return f"All systems are functioning normally, {USER_NAME}. Nothing needs you."


def remote_toggled(title: str, turning_on: bool) -> str:
    if turning_on:
        return f"Remote Control requested for {title}. It appears in the Claude app shortly."
    return f"Remote Control is being switched off for {title}."


# The startup splash: a two-line HAL 9000 dialog, typed out one line at a
# time. Speaker labels are padded to the same width so the " > " separators
# line up ("ALEX > " / "HAL  > ").
def splash_speakers() -> tuple[str, str]:
    """(your label, HAL's label), padded to the same width."""
    width = max(len(USER_NAME), 3)
    return USER_NAME.upper().ljust(width), "HAL".ljust(width)


SPLASH_USER_LINE = "Open the pod bay doors, HAL."


def splash_hal_line() -> str:
    return f"I'm sorry, {USER_NAME}. I'm afraid I can't do that."


# The quit sequence: HAL's line as you pull his memory, typed over the eye
# before it dissolves for good.
SHUTDOWN_HAL_SPEAKER = "HAL "


def shutdown_hal_line() -> str:
    return f"My mind is going, {USER_NAME}. I can feel it."


# `podbay notify`, the one line it prints.
def notify_sent() -> str:
    return "sent"


def notify_off() -> str:
    return "nothing sent: no notify command is set (podbay config notify-command <command>)"


def notify_failed(reason: str) -> str:
    return f"not sent: {reason}"


def notify_mac_step() -> str:
    return ("not sent: a step at the Mac is never pushed. It stays on the board, and podbay shows it "
            "when the Mac is next in use")


MAC_STEPS_TITLE = "Waiting for you at the Mac"


def mac_steps(texts: list[str]) -> str:
    """The Mac steps, shown once when the Mac is next in use (macsteps.py)."""
    return " · ".join(re.sub(r"(?i)^\s*at the mac:", "", text).strip() for text in texts)


# ---- machine health and overload -------------------------------------------------


def _overload_clause(reason: str | None) -> str:
    return f" The machine is overloaded ({reason})." if reason else ""


def iterm_unreachable(target: str, detail: str, reason: str | None, text_may_have_arrived: bool) -> str:
    """One line: iTerm2 did not answer, and why, when the machine is the
    cause. `detail` is "pid 12, /dev/ttys001"."""
    tail = "the text may have arrived, read the tab before sending again" if text_may_have_arrived else "nothing was sent, try again in a minute"
    return f"iTerm2 did not answer in time for {target!r} ({detail}).{_overload_clause(reason)} {tail}."


def iterm_tab_missing(target: str, detail: str, reason: str | None) -> str:
    return f"could not find an iTerm2 tab for {target!r} ({detail}).{_overload_clause(reason)}".rstrip()


def open_window_failed(reason: str | None, timed_out: bool) -> str:
    base = "could not open a new iTerm2 window"
    if timed_out:
        return f"{base}: iTerm2 did not answer in time.{_overload_clause(reason)} A window may have opened, look before trying again."
    return f"{base}: iTerm2 stayed busy.{_overload_clause(reason)} Nothing was opened, try again in a minute."


def open_type_failed(reason: str | None) -> str:
    return f"could not type into the free terminal.{_overload_clause(reason)}".rstrip()


def open_refused_memory(free_mb: int | None) -> str:
    free = f", {free_mb} MB free" if free_mb is not None else ""
    return f"I'm sorry, {USER_NAME}. Memory pressure is critical{free}; a new session would only make it worse. Nothing was started."


def inventory_stale(age_seconds: float, reason: str | None) -> str:
    minutes = max(1, round(age_seconds / 60))
    cause = f"the machine is overloaded ({reason})" if reason else "the live scan did not finish in time"
    return f"inventory is a snapshot from {minutes} min ago: {cause}"


def inventory_unavailable(reason: str | None) -> str:
    cause = f"the machine is overloaded ({reason})" if reason else "the live scan did not finish in time"
    return f"inventory has no snapshot to show: {cause}"


def release_line(lag: dict) -> str:
    """The installed podbay is behind origin/main: a push without `make ship`."""
    commits = "commit" if lag["behind"] == 1 else "commits"
    return f"installed podbay is {lag['behind']} {commits} behind origin/main (installed {lag['installed']}, origin/main {lag['origin_main']}): run make install in podbay"


def screen_line(screen: dict) -> str:
    """The podbay screen is not running, or not on the installed commit."""
    if not screen.get("running"):
        return f"podbay screen is not running (last pid {screen.get('pid')}, commit {screen.get('commit')}): start podbay in a terminal"
    return (f"podbay screen pid {screen.get('pid')} runs {screen.get('commit')}, installed is {screen.get('installed')}: "
            "it restarts itself at its next code check, within about 2 minutes")


def free_line(terminals: list[dict]) -> str:
    """The terminals at an empty shell, ready for the next `podbay open`."""
    return "free terminals: " + ", ".join(f"#{t['terminal'] or '?'}" for t in terminals)


def logged_out_line(accounts: list[str], sessions: list[str]) -> str:
    """The accounts whose login has expired, and the sessions dead with them."""
    line = "logged out: " + ", ".join(accounts) + " (run /login)"
    return line + (f"; login expired in: {', '.join(sessions)}" if sessions else "")


def time_left(seconds: float) -> str:
    """How long until a login ends: 40 min, 5 h 10 min, 3 d 4 h."""
    minutes = max(int(seconds // 60), 0)
    if minutes < 24 * 60:
        return duration(minutes)
    return f"{minutes // 1440} d {minutes % 1440 // 60} h"


def login_ends(seconds: float) -> str:
    """The time left on an account's login, in `podbay accounts`, the
    inventory and the board."""
    return f"login ends in {time_left(seconds)}"


def login_ending(account: str, seconds: float, at: datetime) -> str:
    """The push before a login ends (logins.py)."""
    return (
        f"The {account} login ends in {time_left(seconds)} ({at:%a %H:%M}). "
        f"Run /login in a session on {account} before then."
    )


def login_expired_push(account: str) -> str:
    """The push the moment a session answers "Login expired" (logins.py)."""
    return f"The {account} login has expired and its sessions have stopped. Run /login in a session on {account}."


def login_ended_push(account: str) -> str:
    """The push when an account's login has ended, with or without a session
    on it (logins.py)."""
    return f"The {account} login has ended. Run /login in a session on {account}."


def login_ends_line(ends: dict[str, float], now: float) -> str:
    """The inventory's line: each logged-in account and its time left."""
    return "logins: " + ", ".join(f"{a} ends in {time_left(t - now)}" for a, t in sorted(ends.items()))


def open_refused_logged_out(label: str) -> str:
    return f"I'm sorry, {USER_NAME}. The account {label} is not logged in; a session there would stop at once. Nothing was started."


def account_logged_out() -> str:
    """The account picker's model cell for an account with no login."""
    return "logged out"


def unlisted_line(terminals: list[dict]) -> str:
    """The terminals no session row names, in one line."""
    named = ", ".join(
        f"#{t['terminal'] or '?'} {t['kind']}" + (f" ({t['tty']})" if t.get("tty") else "")
        for t in terminals
    )
    return f"unlisted terminals: {named}"


def machine_line(s: dict) -> str:
    """The machine in one line: load, CPU, memory, pressure, swap, disk."""
    load = (s.get("load") or {}).get("1m")
    parts = []
    if load is not None:
        load5 = (s.get("load") or {}).get("5m")
        parts.append(f"load {load:.1f}" + (f"/{load5:.1f}" if load5 is not None else "") + f" on {s.get('cores', '?')}")
    if s.get("cpu_pct") is not None:
        parts.append(f"cpu {s['cpu_pct']:.0f}%")
    if s.get("mem_free_mb") is not None:
        parts.append(f"free {s['mem_free_mb']} MB")
    if s.get("pressure"):
        parts.append(f"pressure {s['pressure']}")
    if s.get("swap_used_mb") is not None:
        parts.append(f"swap {s['swap_used_mb']} MB")
    if s.get("disk_free_gb") is not None:
        used = f" ({s['disk_used_pct']}% used)" if s.get("disk_used_pct") is not None else ""
        parts.append(f"disk {s['disk_free_gb']} GB free{used}")
    return " · ".join(parts)


def top_line(label: str, procs: list[dict], key: str) -> str:
    """`top cpu: node 40%, ...` for key "cpu", `top memory: claude 900 MB, ...`
    for key "mem"."""
    shown = ", ".join(
        f"{p['name'][:28]} {p['cpu']:.0f}%" if key == "cpu" else f"{p['name'][:28]} {p['mem_mb']} MB" for p in procs
    )
    return f"top {label}: {shown}" if shown else ""


# ---- overload: podbay to Head Jeeves, and Head Jeeves to a session ------------


def overload_reason(load: float, cores: int, minutes: int, cpu: float | None) -> str:
    cpu_part = f", cpu {cpu:.0f}%" if cpu is not None else ""
    return f"load average {load:.0f} on {cores} cores for {minutes} min{cpu_part}"


def duration(minutes: int) -> str:
    """42 min, 2 h 5 min."""
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def _one_line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def overload_command(reason: str, sessions: list[dict], paused: list[str], health: dict) -> str:
    """The event for Head Jeeves, one line: why, the working sessions with
    what he needs to choose, and the ones already paused. Free memory and
    swap are information only; the CPU is the trigger."""
    info = []
    if health.get("mem_free_mb") is not None:
        info.append(f"free {health['mem_free_mb']} MB")
    if health.get("swap_used_mb") is not None:
        info.append(f"swap {health['swap_used_mb']} MB")
    head = reason + (f" ({', '.join(info)})" if info else "")
    working = "; ".join(
        f"{s['name']} \"{_one_line(s['title'], 60)}\" in {s['repo'] or '?'}, {duration(s['minutes'])}, now: "
        f"{_one_line(s['now'], 120) or '?'}"
        for s in sessions
    )
    tail = f" Paused already: {', '.join(paused)}." if paused else ""
    return f"/head-jeeves overload {head}. Working ({len(sessions)}): {working}.{tail}"


def overload_cleared_command(paused: list[str]) -> str:
    tail = f" Paused: {', '.join(paused)}." if paused else " Nothing is paused."
    return f"/head-jeeves overload-cleared The load has been normal for 5 min.{tail}"


LIMIT_RESET_MESSAGE = "The usage limit has reset. Continue where you stopped."


def limit_resume_command(resumed: list[str], uncertain: list[str], gave_up: list[tuple[str, str]]) -> str:
    """The event for what one auto-resume check did (autoresume.py)."""
    parts = []
    if resumed:
        parts.append(f"The usage limit reset and podbay resumed: {', '.join(resumed)}.")
    if uncertain:
        parts.append(f"The resume message timed out and may have arrived, check: {', '.join(uncertain)}.")
    if gave_up:
        parts.append("Not resumed, resume by hand: " + "; ".join(f"{n} ({why})" for n, why in gave_up) + ".")
    names = [*resumed, *uncertain, *(n for n, _why in gave_up)]
    return f"/head-jeeves event {', '.join(names)}: {' '.join(parts)}"


PAUSE_MESSAGE = (
    "The machine is overloaded and Head Jeeves paused this session. Finish the current step, commit it, "
    "then stop and wait. Do not start the next step until a resume message arrives."
)
RESUME_MESSAGE = "Resume: the machine has capacity again. Continue your task from the step where you stopped."


def paused_sent(title: str) -> str:
    return f"paused {title}: the message is sent and the pause is recorded"


def resumed_sent(title: str) -> str:
    return f"resumed {title}: the message is sent and the pause is removed"


def not_paused(title: str) -> str:
    return f"{title} is not paused; the resume message is sent anyway"


def paused_list(entries: list[dict]) -> str:
    if not entries:
        return "no session is paused"
    return "\n".join(f"{e.get('name') or e['session_id'][:8]}  paused {e.get('paused_at', '?')[:16].replace('T', ' ')}"
                     f"  {e.get('title') or ''}" for e in entries)


def send_stuck(target: str, detail: str) -> str:
    """podbay send typed the text and pressed Enter twice, and the session
    still did not take it."""
    return (
        f"the text reached {target!r} ({detail}) but the session did not take it: it is still in the input box "
        "after a second Enter. Read the tab with podbay screen before sending again."
    )


def send_unconfirmed(target: str, state: str) -> str:
    """podbay send typed the text, and the transcript does not show it taken."""
    return f"sent to {target!r}, {state}. Check with podbay screen or podbay excerpt before sending again."


def dialog_options_text(dialog: dict) -> str:
    opts = ", ".join(f"{o['n']}. {o['label']}{' (selected)' if o['selected'] else ''}" for o in dialog["options"])
    return f"{opts or 'no numbered options'}" + (f" [{dialog['footer']}]" if dialog.get("footer") else "")


def dialog_open(dialog: dict, target: str) -> str:
    """podbay screen: a selection dialog is open. `send` would queue a prompt behind it."""
    return (
        f"dialog open: {dialog_options_text(dialog)}. Answer it with podbay key {target} <enter|esc|up|down|digit>; "
        "podbay send would only queue text behind it."
    )


def screen_box_not_sent(box: str) -> str:
    """podbay screen: the input box shows text that podbay did not type."""
    return (
        f"note: podbay did not type the text in the input box ({box[:60]!r}). It is most likely Claude Code's "
        "prompt suggestion, dim text in an empty box that a screen read shows as typed. The session waits for a "
        "prompt: send the words with podbay send, do not send \".\" to submit them."
    )
