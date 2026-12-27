"""Textual podbay app + CLI entry point.

`podbay` launches the TUI, a status screen that also keeps Head Jeeves
running and fed; `podbay list` prints the same rows as plain text. `podbay
focus <sessionName|pid>` jumps straight to a tab. The other subcommands are
Head Jeeves' instrument: inventory, excerpt, send, open, close, board,
notify, config.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from rich.console import Group, RenderableType
from rich.markdown import Markdown
from rich.text import Text
from rich.theme import Theme
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import DataTable, Footer, Input, Label, Static

from . import config
from . import glyphs
from . import board
from . import boardview
from . import hal
from . import inventory as inventory_mod
from . import mood
from . import reviewer
from . import iterm as iterm_mod
from . import machine as machine_mod
from . import macsteps
from .accounts import REMOVED_LABELS, Account, by_label, removed_message, credential_logged_out, discover, logged_in, logged_out_labels, login_deadline, login_deadlines, login_stamp, read_credential
from . import autoresume
from . import logins as logins_mod
from . import logs
from . import notifications
from . import notify as notify_mod
from . import opened as opened_mod
from . import overload as overload_mod
from . import paused as paused_mod
from . import quota
from . import mobile as mobile_mod
from . import selfupdate
from . import snapshot as snapshot_mod
from . import sources
from . import usage
from . import voice
from .inventory import build_payload, inventory_payload, render_status, render_table
from .model import (
    WAITING_ORANGE,
    asks_user,
    DUE,
    EMPTY,
    HEAD_JEEVES_NAME,
    HOME_BASE,
    find_session,
    is_head_jeeves,
    NEEDS_YOU,
    PARKED,
    SHELL,
    STALLED,
    STATUS_LABELS,
    WORKING,
    WATCHING,
    Session,
    humanize_age,
    repo_groups,
    shared_repos,
    sort_key,
)
from .splash import FADE_IN_SECONDS, FADE_OUT_SECONDS, ShutdownScreen, SplashScreen
from .state import STATE_PATH, StateStore, ParseError, parse_when

log = logging.getLogger(__name__)

RECAP_WIDTH = 80
TRANSCRIPT_LIMIT = 40

# HAL 9000: black ground, red eye/accent, dim amber/white body text.
HAL_RED = "#e0201f"
HAL_AMBER = "#ffb000"
HAL_TEXT = "#d9c9a0"
HAL_BLACK = "#000000"
# Header wording that isn't a coloured percentage: dim on purpose, so the
# severity colours are the only thing that pops in the bar.
HAL_HEADER_GRAY = "#808080"

# Rich's default markdown styles are cyan-on-black; restyle to the HAL palette
# (amber accents, no coloured backgrounds) so transcript code is easy on the eyes.
HAL_MARKDOWN_THEME = Theme(
    {
        "markdown.code": f"{HAL_AMBER}",
        "markdown.code_block": f"{HAL_TEXT} on #1a1a1a",
        "markdown.list": HAL_TEXT,
        "markdown.item.bullet": f"bold {HAL_AMBER}",
        "markdown.item.number": HAL_AMBER,
        "markdown.h1": f"bold underline {HAL_AMBER}",
        "markdown.h2": f"bold {HAL_AMBER}",
        "markdown.h3": f"bold {HAL_AMBER}",
        "markdown.h4": f"italic {HAL_AMBER}",
        "markdown.block_quote": f"italic {HAL_TEXT}",
        "markdown.link": HAL_AMBER,
        "markdown.link_url": f"underline {HAL_AMBER}",
        "markdown.table.border": HAL_RED,
        "markdown.table.header": f"bold {HAL_AMBER}",
    }
)

# Row text style by derived status; DUE/NEEDS_YOU/STALLED keep the default
# body colour and only get their state cell coloured.
ROW_STYLES = {
    WORKING: "dim green",
    WATCHING: "dim #2e8b57",
    EMPTY: "dim #5f87af",
    PARKED: "dim #9a9a9a",
    SHELL: "dim #6a6a6a",
}
# Red = a finished turn waiting for a prompt; amber = mid-turn and silent,
# usually a permission prompt.
WAITING_STYLE = f"bold {WAITING_ORANGE}"
UNREAD_GLYPH = "●"
UNREAD_STYLE = f"bold {HAL_AMBER}"
STATE_STYLES = {
    DUE: f"bold {HAL_RED}",
    NEEDS_YOU: f"bold {HAL_RED}",
    STALLED: f"bold {HAL_AMBER}",
}

# A terminal read is a ~250ms blocking AppleScript call, so it waits for the
# cursor to settle and the result stays usable for a moment afterwards.
TABLE_REFRESH_SECONDS = 3
CODE_CHECK_SECONDS = 30
# A new install waits for the running polls to end, and no new poll starts
# meanwhile. After this long it stops waiting for anything but an `open`,
# which a restart would cut off half way.
RESTART_PATIENCE_SECONDS = 120
# `claude -p /usage` costs no tokens but takes ~5.5s of CPU and leaves a
# transcript behind, and the figure moves in whole percent over minutes.
USAGE_REFRESH_SECONDS = 600
MACHINE_REFRESH_SECONDS = 15
LOGIN_CHECK_SECONDS = 60  # the warnings and the expired push (logins.py)

SHELL_READ_DEBOUNCE = 0.25
SHELL_TEXT_TTL = 3.0

# Every column but Recap is fixed; Recap takes what is left so the window
# number stays on screen at the right edge (None = sized here, not fixed).
# Order: " ", State, Age, CTX, Model, Acct, RC, Mood, Dir, Repos, Wait, Title, Recap, Parked, #.
COLUMN_WIDTHS = [1, 11, 4, 4, 12, 8, 2, 2, 14, 18, 4, 38, None, 11, 3]
TITLE_COLUMN = 11
RECAP_COLUMN = 12  # index into COLUMN_WIDTHS of the one sized at runtime
# The last prompts of this session read heated (see mood.py).
HOT_GLYPH = "⚡"
HOT_STYLE = f"bold {HAL_AMBER}"
# Head Jeeves' row: a hue no status uses, whatever his own status is.
HEAD_JEEVES_STYLE = "bold #5fd7ff"
HEAD_JEEVES_GLYPH = "◉"
# How long a just-started Head Jeeves may take to show up idle before the
# queued command is dropped.
HEAD_JEEVES_LAUNCH_TIMEOUT = timedelta(seconds=90)
# Head Jeeves is the session the phone is bridged to, so a full context is
# compacted in place, never replaced (config head-jeeves-compact-at). First
# he gets HEAD_JEEVES_PRECOMPACT: he files what he learned and cleans up his
# memory (skills/head-jeeves/SKILL.md, "/head-jeeves precompact"). Once he
# has answered it, or after HEAD_JEEVES_PRECOMPACT_LIMIT, the /compact. The
# focus names what the summary must carry; everything else he needs is in
# files (see "What survives a compact" in skills/head-jeeves/SKILL.md).
# One line: a slash command's arguments end at the first newline.
HEAD_JEEVES_COMPACT = (
    "/compact Keep, each with its exact value: every open decision "
    "waiting on the user; shipped work the user has not tested yet, with its URL and steps; "
    "every session you started that is still running and what each is for; pushes held for "
    "quiet hours; and the standing rules from your skill and memory. "
    "Drop transcripts, excerpts and tool output."
)
HEAD_JEEVES_COMPACT_EVERY = timedelta(minutes=30)
HEAD_JEEVES_PRECOMPACT = "/head-jeeves precompact"
# How long he may take over the precompact. A /compact typed into a busy
# session would wait behind his turn, so past this the round is dropped and
# the next one starts with a fresh precompact HEAD_JEEVES_COMPACT_EVERY later.
HEAD_JEEVES_PRECOMPACT_LIMIT = timedelta(minutes=20)
# A review file that lands within this of a scan is "new": toast it.
REVIEWS_POLL_SECONDS = 5
# Remote Control on: the session can be driven from the phone or the web.
REMOTE_GLYPH = "⇅"
REMOTE_STYLE = "bold #5fd7ff"
# The account label in the header, in front of each account's quota group.
ACCOUNT_TONE = "label"
ACCOUNT_STYLE = f"bold {HAL_AMBER}"
ACCOUNT_PICK_KEYS = "123456789"
ACCOUNT_SEPARATOR = "  │  "
RECAP_MIN_WIDTH = 12

# One row per user-facing action: (key, textual action name, footer label).
# New actions (snooze rules, filters, ...) are added here only.
ACTIONS = [
    ("p", "park", "Park"),
    ("u", "unpark", "Unpark"),
    ("t", "toggle_transcript", "Transcript"),
    ("m", "message", "Message"),
    ("j", "message_head_jeeves", "Message Head Jeeves"),
    ("b", "board", "Board"),
    ("o", "open_session", "Open"),
    ("h", "history", "History"),
    ("v", "view_review", "Review"),
    ("r", "refresh", "Refresh"),
    ("q", "quit", "Quit"),
]


def _short_recap(recap: str | None) -> str:
    if not recap:
        return ""
    single_line = " ".join(recap.split())
    if len(single_line) > RECAP_WIDTH:
        return single_line[: RECAP_WIDTH - 1] + "…"
    return single_line


def _parked_str(session: Session) -> str:
    if session.parked_until is None:
        return ""
    return session.parked_until.strftime("%m-%d %H:%M")


def _cell(value: str, style: str | None) -> Text | str:
    return Text(value, style=style) if style else value


# Context-usage colour thresholds, matching the status-line script: green
# while there's plenty of room left, escalating to red near the ceiling.
def _ctx_color(pct: float) -> str:
    if pct <= 40:
        return "green"
    if pct <= 70:
        return "yellow"
    if pct <= 90:
        return "bright_red"
    return "red"


def _ctx_cell(pct: float | None) -> Text | str:
    if pct is None:
        return ""
    return Text(f"{pct:.0f}%", style=_ctx_color(pct))


PROJECTION_TONE_STYLES = {"ok": "green", "warn": "yellow", "alert": "red"}


def _header_text(segments: list) -> Text:
    """Render voice.header_segments()/limits_segments() as one Text: a live
    percentage gets the same severity colour as the CTX column (_ctx_color),
    a projection its own tone (PROJECTION_TONE_STYLES), everything else
    stays dim so that colour is the only thing standing out in the bar."""
    text = Text()
    for content, tone in segments:
        if tone is None:
            style = HAL_HEADER_GRAY
        elif tone == ACCOUNT_TONE:
            style = ACCOUNT_STYLE
        elif isinstance(tone, str):
            style = PROJECTION_TONE_STYLES.get(tone, HAL_HEADER_GRAY)
        else:
            style = _ctx_color(tone)
        text.append(content, style=style)
    return text


def _model_label(model: str | None) -> str:
    """"Opus 5 (1M context)" doesn't fit the column; the context size is the
    only part worth keeping."""
    if not model:
        return ""
    return model.replace(" (1M context)", " 1M").replace(" (1M)", " 1M")


def _dir_label(cwd: str) -> str:
    """Home-relative, and only the last two segments of anything deeper --
    the repo name is what identifies a terminal, not its full path."""
    if not cwd:
        return ""
    home = os.path.expanduser("~")
    path = cwd
    if path == home:
        return "~"
    if path.startswith(home + "/"):
        path = "~/" + path[len(home) + 1:]
    parts = path.split("/")
    if len(parts) > 2:
        return "/".join(parts[-2:])
    return path


def _state_cell(derived: str, row_style: str | None, force_style: str | None = None) -> Text | str:
    """`force_style` (Head Jeeves' colour) wins over the status colours."""
    glyph, word = STATUS_LABELS[derived]
    style = force_style if force_style is not None else STATE_STYLES.get(derived, row_style)
    return _cell(f"{glyph} {word}", style)


# waiting_on["kind"] values (see model.Session docstring) shortened to fit
# the narrow Wait column.
WAIT_ABBREVIATIONS = {
    "ask_user_question": "ask",
    "permission": "perm",
    "question_text": "q?",
    "prompt": "dlg",
    "subagents_running": "sub",
    "interrupted": "int",
}


def _repos_label(session: Session, groups: list[dict]) -> str:
    """repos_touched minus the home base, each starred when edited, comma-joined,
    with a leading marker when this session shares a repo with another."""
    repos = sorted(r for r in session.repos_touched if r != HOME_BASE)
    text = ",".join(r + ("*" if r in session.repos_edited else "") for r in repos)
    if shared_repos(session, groups):
        return f"⇄ {text}" if text else "⇄"
    return text


def _wait_label(session: Session) -> str:
    if not session.waiting_on:
        return ""
    return WAIT_ABBREVIATIONS.get(session.waiting_on.get("kind") or "", "")


# Background polls that can hold up quit, with the longest they can take: the
# thread waits on its subprocess and Python waits on the thread at exit.
POLL_LIMITS = {
    "session scan": 15.0,
    "usage": 30.0,
    "machine": 15.0,
}


def progress_bar(elapsed: float, limit: float, width: int = 20) -> str:
    filled = min(width, int(width * elapsed / limit)) if limit > 0 else 0
    return "▓" * filled + "░" * (width - filled)


class QuitWaitScreen(ModalScreen[None]):
    """Quit while a poll still runs: one line per poll with how long it has
    run against its limit. The app exits when the last one ends; any key
    force-quits (podbay's own child processes are stopped first)."""

    DEFAULT_CSS = """
    QuitWaitScreen {
        align: center middle;
        background: #000000;
    }
    #quit-wait {
        width: 70;
        height: auto;
        border: round #e0201f;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    """

    def __init__(self, polls, on_done, on_force):
        super().__init__()
        self._polls = polls  # () -> {label: started (monotonic)}
        self._on_done = on_done
        self._on_force = on_force

    def compose(self) -> ComposeResult:
        yield Static(id="quit-wait")

    def on_mount(self) -> None:
        self._tick()
        self.set_interval(0.25, self._tick)

    def _tick(self) -> None:
        polls = self._polls()
        if not polls:
            self._on_done()
            return
        now = time.monotonic()
        text = Text("Waiting for background work to finish\n\n", style=f"bold {HAL_AMBER}")
        for label, started in sorted(polls.items()):
            elapsed = now - started
            limit = POLL_LIMITS.get(label, 0.0)
            line = f"{label:<13} {elapsed:4.0f} s"
            if limit:
                line += f" of max {limit:.0f} s  {progress_bar(elapsed, limit)}"
            text.append(line + "\n", style=HAL_TEXT)
        text.append("\nany key: quit now", style="dim")
        self.query_one("#quit-wait", Static).update(text)

    def on_key(self, event) -> None:
        event.stop()
        self._on_force()


def machine_text(health: dict) -> Text:
    """The machine panel: figures, a load sparkline over the recorded hours,
    and the heaviest processes. Amber when the machine is strained, red when
    memory pressure is critical."""
    if not health:
        return Text("")
    reason = health.get("overloaded")
    style = HAL_RED if health.get("pressure") == "critical" else HAL_AMBER if reason else HAL_TEXT
    history = health.get("history") or []
    load = machine_mod.sparkline([p.get("load") for p in history], 30, top=max(1.0, (health.get("cores") or 1) * machine_mod.LOAD_FACTOR))
    free = machine_mod.sparkline([p.get("free") for p in history], 30)
    text = Text()
    text.append(voice.machine_line(health), style=style)
    if load:
        text.append(f"   load {load}", style=style)
    if free:
        text.append(f"   free {free}", style=HAL_HEADER_GRAY)
    if reason:
        text.append(f"\noverloaded: {reason}", style=style)
    for label, key in (("cpu", "cpu"), ("memory", "mem")):
        line = voice.top_line(label, (health.get("top") or {}).get(key, []), key)
        if line:
            text.append(f"\n{line}", style=HAL_HEADER_GRAY)
    return text


def head_jeeves_args(model: str | None) -> str:
    """The `claude` arguments Head Jeeves starts with. A model with the
    `[1m]` tag also gets `--autocompact 1M`: since Claude Code 2.1.334 the
    auto-compact window on 1M models defaults to near 400K (a server-side
    rollout), and since 2.1.336 the status line's used_percentage, which
    drives head_jeeves_compact_at, counts against that window. `/context`
    then reads "/ 400k" on opus[1m]; with the flag it reads "/ 1m"."""
    args = f"-n {HEAD_JEEVES_NAME} --remote-control {HEAD_JEEVES_NAME}"
    if model:
        args += f" --model {shlex.quote(model)}"
        if model.lower().endswith("[1m]"):
            args += " --autocompact 1M"
    return args


def compact_due(
    head: Session,
    now: datetime,
    threshold: int,
    last_compact_at: datetime | None,
    last_sent_at: datetime | None,
) -> bool:
    """Whether Head Jeeves should be compacted now: context use at or above
    `threshold` percent (0 means never), his last turn ended and nothing is
    open (no question or permission dialog, no subagent, no background task),
    his newest turn is younger than the last command podbay typed into him
    (so nothing podbay sent waits unanswered), and the previous compact is at
    least HEAD_JEEVES_COMPACT_EVERY ago."""
    if threshold <= 0 or head.context_pct is None or head.context_pct < threshold:
        return False
    if not head_jeeves_idle(head, now, last_sent_at):
        return False
    if last_compact_at is not None and now - last_compact_at < HEAD_JEEVES_COMPACT_EVERY:
        return False
    return True


def head_jeeves_idle(head: Session, now: datetime, last_sent_at: datetime | None) -> bool:
    """His last turn ended, nothing is open (no question or permission
    dialog, no subagent, no background task), and that turn is younger than
    the last command podbay typed into him."""
    if head.last_turn != "end_turn" or head.last_turn_ts is None:
        return False
    if head.awaiting_prompt or head.derive_status(now) != NEEDS_YOU:
        return False
    return last_sent_at is None or head.last_turn_ts > last_sent_at


def compact_step(
    head: Session,
    now: datetime,
    threshold: int,
    last_compact_at: datetime | None,
    last_sent_at: datetime | None,
    precompact_at: datetime | None,
) -> str | None:
    """The next step of a compact round: "precompact" to send
    HEAD_JEEVES_PRECOMPACT, "compact" to send HEAD_JEEVES_COMPACT once he
    has answered the precompact, "give-up" when he has not within
    HEAD_JEEVES_PRECOMPACT_LIMIT, or None to wait."""
    if precompact_at is None:
        return "precompact" if compact_due(head, now, threshold, last_compact_at, last_sent_at) else None
    if head_jeeves_idle(head, now, max(precompact_at, last_sent_at or precompact_at)):
        return "compact"
    if now - precompact_at >= HEAD_JEEVES_PRECOMPACT_LIMIT:
        return "give-up"
    return None


def build_rows(sessions: list[Session], now: datetime) -> list[dict]:
    ordered = sorted(sessions, key=lambda s: sort_key(s, now))
    groups = repo_groups(sessions)
    rows = []
    for s in ordered:
        derived = s.derive_status(now)
        head = is_head_jeeves(s)
        # A session that asks the user something is orange, the whole row.
        asks = not head and asks_user(s.waiting_on)
        row_style = HEAD_JEEVES_STYLE if head else WAITING_STYLE if asks else ROW_STYLES.get(derived)
        rows.append(
            {
                "session_id": s.session_id,
                "new": _cell(UNREAD_GLYPH, UNREAD_STYLE) if s.unread and not head else "",
                "state": _state_cell(derived, row_style, force_style=HEAD_JEEVES_STYLE if head else WAITING_STYLE if asks else None),
                "age": _cell(humanize_age(s.age_seconds(now)), row_style),
                "ctx": _ctx_cell(s.context_pct),
                "model": _cell(_model_label(s.model), row_style),
                "account": _cell("" if s.is_shell else s.account + (" (removed)" if s.account in REMOVED_LABELS else ""), row_style),
                "remote": _cell(REMOTE_GLYPH, REMOTE_STYLE) if s.remote_session_id else "",
                "mood": _cell(HOT_GLYPH, HOT_STYLE) if not head and mood.is_hot(s.recent_prompts) else "",
                "dir": _cell(_dir_label(s.cwd), row_style),
                "repos": _cell(_repos_label(s, groups), row_style),
                "wait": _cell(_wait_label(s), row_style),
                "title": _cell(f"{HEAD_JEEVES_GLYPH} {s.title}" if head else s.title, row_style),
                "recap": _cell(_short_recap(s.recap), row_style),
                "parked": _cell(_parked_str(s), row_style),
                "win": _cell(f"#{s.terminal}" if s.terminal else "", row_style),
                "session": s,
            }
        )
    return rows


def _detail_line(pairs: list[tuple[str, str | None]], row_style: str | None = None) -> Text:
    """One line of 'a · b · c', skipping the parts that have no value."""
    values = [value for _label, value in pairs if value]
    return Text(" · ".join(values), style=row_style or "")


def _detail_text(session: Session, now: datetime) -> Text:
    """The left panel: a few short grouped lines rather than one label:value
    block per field. Empty fields are left out instead of printed as '-'."""
    derived = session.derive_status(now)
    glyph, word = STATUS_LABELS[derived]
    text = Text()
    text.append(session.title + "\n", style=f"bold {HAL_TEXT}")

    status_bits = [f"{glyph} {word}", humanize_age(session.age_seconds(now))]
    if session.terminal:
        status_bits.append(f"#{session.terminal}")
    text.append(" · ".join(status_bits) + "\n", style=WAITING_STYLE if asks_user(session.waiting_on) else STATE_STYLES.get(derived, HAL_AMBER))

    text.append("\n")
    place = [_dir_label(session.cwd) or session.cwd]
    if session.git_branch:
        place.append(session.git_branch)
    text.append(" · ".join(place) + "\n", style=HAL_TEXT)

    if getattr(session, "is_shell", False):
        if session.tty:
            text.append(session.tty + "\n", style="dim")
        return text

    spec = [session.account, _model_label(session.model)]
    if session.effort:
        spec.append(session.effort)
    if session.context_pct is not None:
        spec.append(f"ctx {session.context_pct:.0f}%")
    if spec:
        text.append(" · ".join(x for x in spec if x) + "\n", style="dim")
    if session.remote_url:
        text.append(f"{REMOTE_GLYPH} remote control on · ", style=REMOTE_STYLE)
        text.append(session.remote_url + "\n", style="dim")
    if mood.is_hot(session.recent_prompts):
        text.append(f"{HOT_GLYPH} the last prompts read heated\n", style=HOT_STYLE)

    if session.parked_until is not None:
        text.append(f"\nparked until {_parked_str(session)}\n", style=HAL_AMBER)
    if session.recap:
        text.append("\n")
        text.append(session.recap.strip() + "\n", style=HAL_TEXT)
    return text


def _render_transcript(entries: list[dict]) -> RenderableType:
    """Assistant turns are markdown (bold, inline code, lists, fences), so
    they render through rich Markdown; user and tool lines stay literal."""
    if not entries:
        return Text("(no conversation yet)")
    blocks: list[RenderableType] = []
    for entry in entries:
        text = entry["text"]
        role = entry["role"]
        if role == "user":
            line = Text(f"▶ {voice.USER_NAME.upper()}  ", style="bold")
            line.append(text)
            blocks.append(line)
        elif role == "assistant":
            blocks.append(Text("● HAL", style="bold"))
            blocks.append(Markdown(text, code_theme="ansi_dark", inline_code_theme="ansi_dark"))
        else:  # tool
            blocks.append(Text(text, style="dim"))
        blocks.append(Text(""))
    return Group(*blocks[:-1])


class AccountScreen(ModalScreen["tuple[Account, str | None] | None"]):
    """Which account a new session runs as: one row per account with the
    strongest model it has room for and its 5-hour and 7-day use, the
    suggested account pre-selected. Enter or the row's digit picks, Escape
    cancels. Returns (account, model); model is None when the account has
    room for no model, and claude then takes the account's default."""

    DEFAULT_CSS = """
    AccountScreen {
        align: center middle;
        background: transparent 60%;
    }
    #account-box {
        width: 72;
        height: auto;
        border: round #c8c8c8;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    #account-box Label {
        color: #d9c9a0;
        margin-bottom: 1;
    }
    #account-table {
        height: auto;
        background: #000000;
        color: #d9c9a0;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, accounts: list[Account], entries: list[dict], suggested: str | None, live_counts: dict[str, int]):
        super().__init__()
        self._accounts = accounts
        self._entries = {e["account"]: e for e in entries}
        self._models = {a.label: quota.best_model(entries, a.label, config.never_suggest_models()) for a in accounts}
        self._suggested = suggested
        self._live_counts = live_counts
        self._done = False

    def _finish(self, value) -> None:
        if self._done:
            return
        self._done = True
        self.dismiss(value)

    def _pick(self, index: int) -> None:
        account = self._accounts[index]
        self._finish((account, self._models[account.label]))

    def compose(self) -> ComposeResult:
        with Vertical(id="account-box"):
            yield Label(voice.account_pick_title())
            yield DataTable(id="account-table", cursor_type="row")

    def on_mount(self) -> None:
        table = self.query_one("#account-table", DataTable)
        table.add_columns(" ", "Account", "Model", "5h", "7d", "Live")
        for i, account in enumerate(self._accounts):
            entry = self._entries.get(account.label) or {}
            live = self._live_counts.get(account.label, 0)
            table.add_row(
                ACCOUNT_PICK_KEYS[i] if i < len(ACCOUNT_PICK_KEYS) else "",
                Text(account.label, style=ACCOUNT_STYLE),
                voice.account_logged_out() if entry.get("logged_out") else self._models[account.label] or voice.account_full(),
                quota._pct(entry.get("five_hour")),
                quota._pct(entry.get("seven_day")),
                str(live) if live else "",
                key=account.label,
            )
        labels = [a.label for a in self._accounts]
        if self._suggested in labels:
            table.move_cursor(row=labels.index(self._suggested))
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        if 0 <= event.cursor_row < len(self._accounts):
            self._pick(event.cursor_row)

    def on_key(self, event) -> None:
        if event.character and event.character in ACCOUNT_PICK_KEYS:
            index = ACCOUNT_PICK_KEYS.index(event.character)
            if index < len(self._accounts):
                event.stop()
                self._pick(index)

    def action_cancel(self) -> None:
        self._finish(None)


class PromptScreen(ModalScreen[str | None]):
    """A single-line input modal. Enter submits, Escape cancels."""

    DEFAULT_CSS = """
    PromptScreen {
        align: center middle;
        background: transparent 60%;
    }
    #prompt-box {
        width: 60;
        height: auto;
        border: round #e0201f;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    #prompt-box Label {
        color: #d9c9a0;
    }
    #prompt-box Input {
        background: #000000;
        color: #d9c9a0;
        border: solid #e0201f;
    }
    #prompt-glyph {
        width: 100%;
        content-align: center middle;
    }
    #prompt-caption {
        width: 100%;
        content-align: center middle;
        margin-bottom: 1;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str, initial: str = "", glyph: glyphs.Glyph | None = None):
        super().__init__()
        self._prompt = prompt
        self._initial = initial
        self._glyph = glyph
        self._done = False

    def _finish(self, value: str | None) -> None:
        # Enter and Escape can race; dismissing twice raises in Textual.
        if self._done:
            return
        self._done = True
        self.dismiss(value)

    def compose(self) -> ComposeResult:
        with Vertical(id="prompt-box"):
            if self._glyph is not None:
                yield Static(self._glyph.art, id="prompt-glyph")
                yield Static(f"[bold {self._glyph.accent}]{self._glyph.caption}[/]", id="prompt-caption")
            yield Label(self._prompt)
            yield Input(value=self._initial, id="prompt-input")

    def on_mount(self) -> None:
        if self._glyph is not None:
            # The border and the input frame take the glyph's accent so the
            # whole modal, not just the art, says which prompt this is.
            self.query_one("#prompt-box").styles.border = ("round", self._glyph.accent)
            self.query_one("#prompt-input", Input).styles.border = ("solid", self._glyph.accent)
        self.query_one("#prompt-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._finish(event.value)

    def action_cancel(self) -> None:
        self._finish(None)


class ReviewScreen(ModalScreen[None]):
    """A saved Head Jeeves review (a checkup or a handover), as Markdown,
    scrollable. Escape or v closes it."""

    DEFAULT_CSS = """
    ReviewScreen {
        align: center middle;
        background: transparent 60%;
    }
    #review-box {
        width: 110;
        height: auto;
        max-height: 40;
        border: round #e0201f;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    """

    BINDINGS = [Binding("escape", "close", "Close"), Binding("v", "close", "Close", show=False)]

    def __init__(self, markdown: str, path: Path):
        super().__init__()
        self._markdown = markdown
        self._path = path

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="review-box"):
            yield Static(Markdown(self._markdown, code_theme="ansi_dark", inline_code_theme="ansi_dark"))
            yield Static(Text(f"\n{self._path}", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#review-box", VerticalScroll).focus()

    def action_close(self) -> None:
        self.dismiss(None)


class BoardScreen(ModalScreen[None]):
    """The board: what the phone app shows, from the same state.json
    (boardview.py, docs/adr/0002-one-phone-app.md). It redraws when the
    screen writes a new state.json or reads new phone messages. Escape or
    b closes it."""

    DEFAULT_CSS = """
    BoardScreen {
        align: center middle;
        background: transparent 60%;
    }
    #board-box {
        width: 120;
        height: 90%;
        border: round #e0201f;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    """

    BINDINGS = [Binding("escape", "close", "Close"), Binding("b", "close", "Close", show=False),
                *[Binding(str(n), f"tested({n})", f"Tested {n}", show=False) for n in range(1, 10)]]

    def __init__(self, state: dict | None, messages: list[dict] | None):
        super().__init__()
        self._state = state
        self._messages = messages

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="board-box"):
            yield Static(boardview.render(self._state, self._messages), id="board-body")

    def on_mount(self) -> None:
        self.query_one("#board-box", VerticalScroll).focus()

    def show(self, state: dict | None, messages: list[dict] | None) -> None:
        self._state, self._messages = state, messages
        self.query_one("#board-body", Static).update(boardview.render(state, messages))

    def action_close(self) -> None:
        self.dismiss(None)

    def action_tested(self, n: int) -> None:
        """Key 1 to 9: the user tested the n-th line of Ready for you to
        test. It is recorded in headlines.json (board.mark_tested) and the
        line leaves the screen at once."""
        shipped = ((self._state or {}).get("board", {}).get("sections", {}) or {}).get("shipped") or []
        if not 1 <= n <= len(shipped):
            return
        line = shipped[n - 1]
        if not board.mark_tested(str(line.get("id") or "")):
            self.notify("Could not mark it tested: no shipped entry in headlines.json.", severity="warning")
            return
        shipped.pop(n - 1)
        self.show(self._state, self._messages)


class HistoryScreen(ModalScreen[None]):
    """Today's notifications and sent warnings, newest first. Escape or h
    closes it."""

    DEFAULT_CSS = """
    HistoryScreen {
        align: center middle;
        background: transparent 60%;
    }
    #history-box {
        width: 110;
        height: auto;
        max-height: 36;
        border: round #e0201f;
        padding: 1 2;
        background: #000000;
        color: #d9c9a0;
    }
    """

    BINDINGS = [Binding("escape", "close", "Close"), Binding("h", "close", "Close", show=False)]

    def __init__(self, entries: list[tuple[datetime, str, str]]):
        super().__init__()
        self._entries = entries

    def compose(self) -> ComposeResult:
        text = Text()
        if not self._entries:
            text.append("No notifications today.")
        for i, (when, kind, message) in enumerate(self._entries):
            if i:
                text.append("\n")
            style = {"error": "bold #e0201f", "warning": "#e0a01f", "sent": "#7fb0d0"}.get(kind, "")
            text.append(f"{when:%H:%M:%S} {kind:<11} ", style=style)
            text.append(message)
        with VerticalScroll(id="history-box"):
            yield Static(text)

    def action_close(self) -> None:
        self.dismiss(None)


class PodbayHeader(Widget):
    """Single-line ship console: ship identity left, quota figures centred,
    scan clock right. Textual's own Header only takes one style for the
    whole title; severity colouring needs per-segment styles, hence this
    stand-in."""

    DEFAULT_CSS = f"""
    PodbayHeader {{
        dock: top;
        width: 100%;
        height: 1;
        background: {HAL_BLACK};
        layout: horizontal;
    }}
    PodbayHeader > Static {{
        height: 1;
        background: {HAL_BLACK};
    }}
    PodbayHeader > #header-ship {{
        width: auto;
        content-align: left middle;
        padding: 0 1;
    }}
    PodbayHeader > #header-quotas {{
        width: 1fr;
        content-align: center middle;
        text-align: center;
    }}
    PodbayHeader > #header-clock {{
        width: auto;
        content-align: right middle;
        padding: 0 1;
    }}
    """

    def compose(self) -> ComposeResult:
        yield Static(id="header-ship")
        yield Static(id="header-quotas")
        yield Static(id="header-clock")

    def update_ship(self, text: Text) -> None:
        self.query_one("#header-ship", Static).update(text)

    def update_quotas(self, text: Text) -> None:
        self.query_one("#header-quotas", Static).update(text)

    def update_clock(self, text: str) -> None:
        self.query_one("#header-clock", Static).update(Text(text, style=HAL_HEADER_GRAY))


class PodbayApp(App):
    TITLE = "podbay"
    BINDINGS = [
        Binding("enter", "focus_selected", "Focus"),
        Binding("escape", "escape_pressed", "", show=False),
        *[Binding(key, action, label) for key, action, label in ACTIONS],
    ]
    CSS = f"""
    Screen {{
        background: {HAL_BLACK};
        color: {HAL_TEXT};
    }}
    Footer {{
        background: {HAL_BLACK};
        color: {HAL_RED};
    }}
    FooterKey {{
        background: {HAL_BLACK};
        color: {HAL_RED};
        text-style: bold;
    }}
    FooterLabel {{
        background: {HAL_BLACK};
        color: {HAL_TEXT};
    }}
    #table {{
        height: 45%;
        background: {HAL_BLACK};
        color: {HAL_TEXT};
        border-bottom: solid {HAL_RED};
    }}
    DataTable > .datatable--header {{
        background: {HAL_BLACK};
        color: {HAL_RED};
        text-style: bold;
    }}
    DataTable > .datatable--odd-row {{
        background: {HAL_BLACK};
    }}
    DataTable > .datatable--even-row {{
        background: {HAL_BLACK};
    }}
    DataTable > .datatable--cursor {{
        background: #3a0000;
        color: #ffffff;
    }}
    #lower {{
        height: 1fr;
    }}
    #detail {{
        width: 48;
        height: 1fr;
        border: solid {HAL_RED};
        padding: 1 2;
        background: {HAL_BLACK};
        color: {HAL_TEXT};
    }}
    #transcript {{
        width: 1fr;
        height: 1fr;
        border: solid {HAL_RED};
        padding: 0 1;
        background: {HAL_BLACK};
        color: {HAL_TEXT};
    }}
    #transcript:focus {{
        border: solid #ffffff;
    }}
    #machine {{
        height: auto;
        padding: 0 1;
        color: {HAL_HEADER_GRAY};
    }}
    """

    def __init__(
        self,
        state_store: StateStore | None = None,
        iterm_lister: iterm_mod.ItermLister | None = None,
        no_splash: bool = False,
        backdrop: list[str] | None = None,
        notifications_path: Path | None = None,
        accounts: list[Account] | None = None,
        voice_mode: str = hal.VOICE_OFF,
        head_jeeves: bool = False,
        head_jeeves_model: str | None = config.HEAD_JEEVES_MODEL,
        reviews_dir: Path | None = None,
        head_jeeves_account: str | None = None,
        head_jeeves_compact_at: int = config.HEAD_JEEVES_COMPACT_AT,
        ask_name: bool = False,
    ):
        super().__init__()
        # The first start asks how HAL should address you (voice.USER_NAME)
        # before the splash, which says the name. Only main() asks.
        self._ask_name = ask_name
        # HAL's remarks (hal.py). Off unless asked: a test or a script that
        # mounts the app must not toast about the real sessions.
        self._voice_mode = voice_mode
        self._hal = hal.Memory()
        self._limit_check_running = False
        # Head Jeeves (skills/head-jeeves, reviewer.py): a standing session
        # podbay starts and feeds. Off unless asked, for the same reason: it
        # starts a Claude session and sends it work that spends tokens.
        self._head_jeeves = head_jeeves
        self._head_jeeves_model = head_jeeves_model
        self._reviews_dir = reviews_dir
        self._head_jeeves_account_label = head_jeeves_account
        # {"follow_up": <command to send once he is up>, "launched_at": datetime}
        self._head_jeeves_pending: dict | None = None
        # The session podbay primed as Head Jeeves: his /rename takes a few
        # scans to show in the registry, and he is him in the meantime.
        self._head_jeeves_id: str | None = None
        # The last command podbay typed into him, and the last /compact: a
        # compact goes only once he has answered everything podbay sent.
        self._head_jeeves_sent_at: datetime | None = None
        self._stale_fresh_since: dict[str, datetime] = {}  # board.stale_to_tell
        self._head_jeeves_compacted_at: datetime | None = None
        # When the precompact of the round in progress went in; None between rounds.
        self._head_jeeves_precompact_at: datetime | None = None
        self._head_jeeves_compact_at = head_jeeves_compact_at
        self._reviews_seen: dict[str, float] | None = None  # file -> mtime, None until the first look
        # The board screen's inputs: the last state.json and, with the phone
        # app on, the last 7 days of phone messages (boardview.py).
        self._board_state: dict | None = None
        self._phone_messages: list[dict] | None = None
        self._mobile_uploader: mobile_mod.Uploader | None = None
        self._mobile_sites: mobile_mod.SitesUploader | None = None
        self.state_store = state_store or StateStore()
        self.iterm_lister = iterm_lister or iterm_mod.ItermLister()
        # Every Claude Code config dir on the machine (see accounts.py); the
        # table, the header quotas, open and resume all work per account.
        self._accounts: list[Account] = accounts or discover()
        self.no_splash = no_splash
        self.backdrop = backdrop
        self._quitting = False
        self._force_quit = False
        self._restart = False
        # monotonic time the installed code moved; no poll starts after it
        self._restart_waiting_since: float | None = None
        self._code_version = selfupdate.code_version()
        # label -> monotonic start, for each poll whose thread is running
        self._polls: dict[str, float] = {}
        self.rows: list[dict] = []
        self._row_keys: list[str] = []
        self._transcript_cache: dict[str, tuple[float, int, list[dict]]] = {}
        self._last_transcript_session: str | None = None
        self._scanning = False
        self._last_scan_at: datetime | None = None
        self._usage_scanning = False
        self._machine: dict = {}
        self._machine_scanning = False
        # account label -> per-model weekly entries from `claude -p /usage`
        self._usage_entries: dict[str, list[dict]] = {}
        self._live_sessions: dict[str, Session] = {}
        self._col_keys: list = []
        # account label -> sources.newest_limits() of that account's snapshots
        self._limits: dict[str, dict] = {}
        self._limits_now: datetime = datetime.now()
        self._shell_text_cache: dict[str, tuple[float, str]] = {}
        self._shell_read_timer = None
        # Notification history for `h`. Only main() passes a file path, so a
        # test never appends to the real history; without one it stays in memory.
        self._notifications_path = notifications_path
        self._notification_log: list[tuple[datetime, str, str]] = []
        try:
            self._own_tty: str | None = os.ttyname(0)
        except OSError:
            self._own_tty = None

    def _handle_exception(self, error: Exception) -> None:
        # Textual prints the traceback only after it has restored the
        # terminal, and the next podbay run in the same tab scrolls it away.
        log.critical("unhandled exception, the TUI is exiting", exc_info=error)
        super()._handle_exception(error)

    def compose(self) -> ComposeResult:
        yield PodbayHeader(id="header")
        yield DataTable(id="table", cursor_type="row")
        yield Static(id="machine")
        with Horizontal(id="lower"):
            yield Static(id="detail")
            with VerticalScroll(id="transcript"):
                yield Static(id="transcript-body")
        yield Footer()

    def on_mount(self) -> None:
        self.console.push_theme(HAL_MARKDOWN_THEME)
        table = self.query_one("#table", DataTable)
        self._col_keys = table.add_columns(
            " ", "State", "Age", "CTX", "Model", "Acct", "RC", "⚡", "Dir", "Repos", "Wait", "Title", "Recap", "Parked", "#"
        )
        for key, width in zip(self._col_keys, COLUMN_WIDTHS):
            if width:
                self._set_column_width(key, width)
        self.call_after_refresh(self._fit_recap_column)
        self.sub_title = ""
        self._update_header()
        # Kick off the first background scan before the splash even renders,
        # so the table is already populated by the time it's dismissed.
        self.trigger_refresh()
        self.set_interval(TABLE_REFRESH_SECONDS, self.trigger_refresh)
        self._refresh_usage()
        self.set_interval(USAGE_REFRESH_SECONDS, self._refresh_usage)
        self._refresh_machine()
        self.set_interval(MACHINE_REFRESH_SECONDS, self._refresh_machine)
        self.set_interval(CODE_CHECK_SECONDS, self._check_code_version)
        self.set_interval(LOGIN_CHECK_SECONDS, self._check_logins)
        self.set_interval(autoresume.CHECK_SECONDS, self._check_limit_stops)
        # state.json is built every minute whether or not the phone app is
        # on: the board screen (key b) reads it too.
        self.set_interval(mobile_mod.SNAPSHOT_EVERY, self._mobile_snapshot)
        self.call_later(self._mobile_snapshot)
        if config.mobile_on():
            self._mobile_uploader = mobile_mod.Uploader()
            self._mobile_sites = mobile_mod.SitesUploader()
            self._mobile_store = mobile_mod.Store()
            self.set_interval(mobile_mod.POLL_EVERY, self._mobile_poll)
        if self._ask_name:
            self.screen.styles.opacity = 0.0
            self.push_screen(PromptScreen(voice.name_question(), glyph=glyphs.MESSAGE), self._name_given)
        else:
            self._start_splash()

    def _name_given(self, value: str | None) -> None:
        """Save the name the first start asked for. Escape or an empty line
        keeps the login name for now and asks again at the next start."""
        name = voice.clean_name(value or "")
        if name:
            config.set_value("user-name", name)
            voice.set_user_name(name)
        self._start_splash()

    def _start_splash(self) -> None:
        main = self.screen
        if self.no_splash:
            main.styles.opacity = 1.0
            return
        # The main screen starts fully dark and fades in once the splash
        # has dissolved to black, so splash -> app is one continuous fade.
        main.styles.opacity = 0.0
        self.push_screen(
            SplashScreen(backdrop=self.backdrop),
            lambda _result: main.styles.animate("opacity", 1.0, duration=FADE_IN_SECONDS),
        )

    def action_quit(self) -> None:
        """Quit through the eye: the main screen fades to black, HAL's
        shutdown line plays over the eye, then the app exits. A second key
        during the sequence exits at once; --no-splash exits at once."""
        if self.no_splash or self._quitting:
            self._quitting = True
            self._exit_when_idle()
            return
        self._quitting = True
        main = self.screen
        main.styles.animate(
            "opacity",
            0.0,
            duration=FADE_OUT_SECONDS,
            on_complete=lambda: self.push_screen(ShutdownScreen(on_complete=self._exit_when_idle)),
        )

    @contextmanager
    def _polling(self, label: str):
        """Mark a poll as running for the quit wait screen."""
        self._polls[label] = time.monotonic()
        try:
            yield
        finally:
            self._polls.pop(label, None)

    def _check_code_version(self) -> None:
        """`make install` moved the installed copy to a new commit: leave so
        run_screen starts the screen again on it. The scan runs every 3 s and
        takes a good part of that on a loaded Mac, so a moment with no poll
        running may never come: once the code moved no new poll starts, and
        after RESTART_PATIENCE_SECONDS only an `open` still holds the restart."""
        if self._quitting or not selfupdate.changed(self._code_version, selfupdate.code_version()):
            return
        now = time.monotonic()
        if self._restart_waiting_since is None:
            self._restart_waiting_since = now
            log.info("installed code changed from %s: waiting for polls: %s", self._code_version, ", ".join(sorted(self._polls)) or "none")
        patient = now - self._restart_waiting_since < RESTART_PATIENCE_SECONDS
        if any(patient or label.startswith("open ") for label in self._polls):
            return
        log.info("installed code changed from %s: restarting", self._code_version)
        self._restart = True
        self._quitting = True
        self.exit()

    def _exit_when_idle(self) -> None:
        """Exit now when no poll runs, else show the wait screen (once)."""
        if not self._polls:
            self.exit()
        elif not isinstance(self.screen, QuitWaitScreen):
            self.push_screen(QuitWaitScreen(lambda: dict(self._polls), self.exit, self._force_exit))

    def _force_exit(self) -> None:
        """Stop podbay's own child processes and leave without waiting on
        the poll threads; main() then skips the interpreter's thread join."""
        self._force_quit = True
        log.info("force quit while polls ran: %s", ", ".join(sorted(self._polls)))
        try:
            subprocess.run(["pkill", "-TERM", "-P", str(os.getpid())], check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            log.warning("could not stop child processes", exc_info=True)
        self.exit()

    def trigger_refresh(self) -> None:
        """Kick off a background session-gather; called by the periodic
        timer and by 'r'. A no-op while one is already in flight -- the
        gather (registry + transcripts + iTerm2) runs in a worker thread so
        it never blocks the UI loop."""
        if self._scanning or self._quitting or self._restart_waiting_since is not None:
            return
        self._scanning = True
        self._update_header()
        self._gather_worker()

    @work(thread=True, exclusive=True, group="refresh")
    def _gather_worker(self) -> None:
        now = datetime.now()
        with self._polling("session scan"):
            snapshots = sources.read_status_snapshots()
            sessions = sources.gather_sessions(
                self.state_store, self.iterm_lister, status_snapshots=snapshots, accounts=self._accounts
            )
        # A window with no tab is a blank terminal nothing owns: close it.
        if self.iterm_lister.empty_windows():
            iterm_mod.close_empty_windows()
        # A session that quit leaves a free shell: keep only a few spares.
        try:
            trim_free_terminals(sessions, config.spare_terminals())
        except Exception:  # noqa: BLE001 -- tidying must never stop the scan
            log.warning("trimming free terminals failed", exc_info=True)
        limits = {a.label: sources.newest_limits(snapshots, a.label) for a in self._accounts}
        self.call_from_thread(self._apply_refresh, sessions, now, limits)

    def _refresh_machine(self) -> None:
        """Read the machine's health in the background (a few short commands,
        each with a timeout) and redraw its panel; a no-op while one runs."""
        if self._machine_scanning or self._quitting or self._restart_waiting_since is not None:
            return
        self._machine_scanning = True
        self._machine_worker()

    @work(thread=True, exclusive=True, group="machine")
    def _machine_worker(self) -> None:
        try:
            with self._polling("machine"):
                health = machine_mod.snapshot()
        except Exception:  # noqa: BLE001 -- the panel must never take the screen down
            log.warning("machine sample failed", exc_info=True)
            health = {}
        self.call_from_thread(self._apply_machine, health)

    def _apply_machine(self, health: dict) -> None:
        self._machine_scanning = False
        if health:
            self._machine = health
            self._check_overload(health)
        try:
            self.query_one("#machine", Static).update(machine_text(self._machine))
        except NoMatches:
            return  # the screen is already gone

    def _check_overload(self, health: dict) -> None:
        """Tell Head Jeeves when the CPU stays overloaded while two or more
        sessions work, and when it is clear again (overload.py)."""
        if not self._head_jeeves or self._quitting:
            return
        try:
            now = datetime.now()
            history, cores = health.get("history") or [], health.get("cores") or 1
            verdict, reason = overload_mod.assess(history, cores, now.timestamp())
            if verdict == overload_mod.HIGH:  # the pmset log is read only for a candidate
                verdict, reason = overload_mod.assess(history, cores, now.timestamp(), overload_mod.read_wake())
            if verdict is None:
                return
            paused = paused_mod.by_id()
            busy = overload_mod.working(list(self._live_sessions.values()), set(paused), now)
            state = overload_mod.read_state()
            command, new_state = overload_mod.step(state, verdict, reason, busy, paused, health, now)
            if command is not None and not self._send_to_head_jeeves(command):
                return  # not delivered: the next sample tries again
            if new_state != state:
                overload_mod.write_state(new_state)
        except Exception:  # noqa: BLE001 -- the check must never take the screen down
            log.warning("overload check failed", exc_info=True)

    def _check_logins(self) -> None:
        """Push a warning before an account's login ends, and one line when
        a session answers "Login expired" (logins.py)."""
        if self._quitting or self._restart_waiting_since is not None:
            return
        self._logins_worker(list(self._live_sessions.values()))

    @work(thread=True, exclusive=True, group="mobile-snapshot")
    def _mobile_snapshot(self) -> None:
        """Build state.json, write it for the board screen, and with the
        phone app on, upload it when it changed or the heartbeat is due
        (mobile.py). A failure is logged and the next minute tries again:
        both views show the age, so a stop is visible."""
        try:
            state = gather_snapshot()
            self._board_state = state
            write_snapshot(state, SNAPSHOT_PATH)
            self.call_from_thread(self._refresh_board_screen)
            self._tell_stale_lines(state)
            self._tell_overdue_orders()
            self._show_mac_steps()
            self._tell_incomplete_lines(state)
            # The sites file first: the snapshot's `sites` stamp shows the
            # tab, so the file must be there when the app sees it.
            if self._mobile_sites is not None and self._mobile_sites.tick(config.mobile_setting("mobile_sites_file")):
                log.debug("mobile sites file uploaded")
            if self._mobile_uploader is not None and self._mobile_uploader.tick(state):
                log.debug("mobile snapshot uploaded")
        except Exception:  # noqa: BLE001 -- the phone's view must never take the TUI down
            log.warning("mobile snapshot failed", exc_info=True)

    def _tell_stale_lines(self, state: dict) -> None:
        """One event to Head Jeeves for each board line that went stale
        (board.stale_lines), once per line and reason, across restarts."""
        if not self._head_jeeves or self._quitting or not self.call_from_thread(self._head_jeeves_up):
            return
        told = board.load_told()
        # Head Jeeves may have deleted an entry since the snapshot was built.
        present, err = board.load_headlines()
        stale = state["board"].get("stale") or []
        if err is None:
            stale = [ln for ln in stale if ln["key"] in present]
        new, keep = board.stale_to_tell(stale, told, getattr(self, "_stale_fresh_since", None))
        for line in new:
            # Re-read per line: the sends take time and he may delete meanwhile.
            if err is None and line["key"] not in board.load_headlines()[0]:
                continue
            if self.call_from_thread(self._send_to_head_jeeves, voice.head_jeeves_event(line['name'], voice.hal_stale_line(line), routine=True)):
                keep[line["key"]] = line["why"]
        if keep != told:
            board.save_told(keep)

    def _tell_overdue_orders(self) -> None:
        """One event to Head Jeeves for each open order of the user's that
        has passed board.ORDER_OPEN_LIMIT, once per order, across restarts."""
        if not self._head_jeeves or self._quitting or not self.call_from_thread(self._head_jeeves_up):
            return
        headlines, err = board.load_headlines()
        if err is not None:
            return  # an unreadable file is not an empty one: keep what was told
        told = board.load_orders_told()
        due, keep = board.overdue_orders(headlines, told)
        for order in due:
            if self.call_from_thread(self._send_to_head_jeeves,
                                     voice.head_jeeves_event(order["key"], voice.hal_order_overdue(order))):
                keep[order["key"]]["told"] = True
        if keep != told:
            board.save_orders_told(keep)

    def _head_jeeves_up(self) -> bool:
        """He is up and takes commands now. While he is starting, a launch
        keeps only one queued command, so a one-time event sent then could
        be replaced by the next and lost: the tell loops wait instead."""
        return self._head_jeeves_pending is None and self._head_jeeves_session() is not None

    def _tell_incomplete_lines(self, state: dict) -> None:
        """One event to Head Jeeves for each decision or shipped line the
        board held off for want of `was` and `now` (board.collect), once per
        entry, while it stays held."""
        if not self._head_jeeves or self._quitting or not self.call_from_thread(self._head_jeeves_up):
            return
        headlines, err = board.load_headlines()
        if err is not None:
            return
        told = board.load_incomplete_told()
        # He may have fixed or deleted an entry since the snapshot was built.
        lines = [ln for ln in state["board"].get("incomplete") or []
                 if ln["key"] in headlines and board.lacks_was_now(headlines[ln["key"]])]
        keep = told & {line["key"] for line in lines}
        for line in lines:
            if line["key"] in keep:
                continue
            if self.call_from_thread(self._send_to_head_jeeves,
                                     voice.head_jeeves_event(line["key"], voice.hal_incomplete_line(line))):
                keep.add(line["key"])
        if keep != told:
            board.save_incomplete_told(keep)

    def _show_mac_steps(self) -> None:
        """Show the open Mac steps once, when the Mac is next in use: a
        toast in the screen and a macOS notification (macsteps.py)."""
        if self._quitting:
            return
        headlines, err = board.load_headlines()
        if err is not None:
            return
        steps = macsteps.pending(headlines)
        shown = macsteps.load_shown()
        if not steps and not shown:
            return
        new, keep = macsteps.to_show(steps, shown, macsteps.idle_seconds() if steps else None)
        if new:
            text = voice.mac_steps([t for _, t in new])
            self.call_from_thread(self.notify, text, title=voice.MAC_STEPS_TITLE, timeout=120)
            macsteps.mac_notification(voice.MAC_STEPS_TITLE, text)
        if keep != shown:
            macsteps.save_shown(keep)

    def _refresh_board_screen(self) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, BoardScreen):
                screen.show(self._board_state, self._phone_messages)

    def action_board(self) -> None:
        """The board screen: the same state.json as the phone app."""
        self.push_screen(BoardScreen(self._board_state, self._phone_messages))

    def _deliver_phone(self, line: str) -> bool:
        """Type one phone message to Head Jeeves. Not while he is off or a
        launch is pending: a pending launch keeps one follow-up only, so a
        second message would replace the first. The poller tries again."""
        if not self._head_jeeves or self._head_jeeves_pending is not None or self._quitting:
            return False
        return self._send_to_head_jeeves(line)

    @work(thread=True, exclusive=True, group="mobile-poll")
    def _mobile_poll(self) -> None:
        """Deliver the messages the phone app queued (mobile.poll)."""
        try:
            for msg_id, outcome in mobile_mod.poll(self._mobile_store, lambda line: bool(self.call_from_thread(self._deliver_phone, line)), tested=board.mark_tested):
                log.info("phone message %s: %s", msg_id, outcome)
            for sub_id, outcome in mobile_mod.register_pushes(self._mobile_store, mobile_mod.run_push_command):
                log.info("phone push subscription %s: %s", sub_id, outcome)
            self._phone_messages = mobile_mod.thread(self._mobile_store)
            self.call_from_thread(self._refresh_board_screen)
        except Exception:  # noqa: BLE001 -- the next poll tries again
            log.warning("phone message poll failed", exc_info=True)

    @work(thread=True, exclusive=True, group="logins")
    def _logins_worker(self, sessions: list[Session]) -> None:
        try:
            logins_mod.check(
                login_deadlines(self._accounts), sessions, datetime.now(), notify_mod.send,
                logged_out=logged_out_labels(self._accounts),
            )
        except Exception:  # noqa: BLE001 -- the check must never take the screen down
            log.warning("login check failed", exc_info=True)

    def _check_limit_stops(self) -> None:
        """Continue the sessions that stopped on a usage limit once it has
        reset, and tell Head Jeeves which (autoresume.py)."""
        if not self._head_jeeves or self._quitting or self._restart_waiting_since is not None or self._limit_check_running:
            return
        self._limit_check_running = True  # a slow pass is never overlapped: exclusive only cancels, and a thread runs on
        self._limit_stops_worker(list(self._live_sessions.values()))

    @work(thread=True, exclusive=True, group="autoresume")
    def _limit_stops_worker(self, sessions: list[Session]) -> None:
        try:
            with self._polling("auto-resume"):
                outcome = autoresume.check(
                    sessions, lambda since: _limit_quota_entries(self._accounts, since), paused_mod.ids(),
                    lambda s, key: _still_on_limit(self._accounts, s, key),
                    lambda s: _session_screen(s), iterm_mod.screen_waits_for_input, _send_limit_resume, datetime.now(),
                )
            if outcome.resumed or outcome.uncertain or outcome.gave_up:
                command = voice.limit_resume_command(outcome.resumed, outcome.uncertain, outcome.gave_up)
                if self.call_from_thread(self._send_to_head_jeeves, command):
                    autoresume.mark_announced()
        except Exception:  # noqa: BLE001 -- the check must never take the screen down
            log.warning("auto-resume check failed", exc_info=True)
        finally:
            self._limit_check_running = False

    def _refresh_usage(self) -> None:
        """Kick off a background /usage refresh; a no-op while one is
        already running -- fetch() takes ~5.5s and must never stall a
        keypress."""
        if self._usage_scanning or self._quitting or self._restart_waiting_since is not None:
            return
        self._usage_scanning = True
        self._usage_worker()

    @work(thread=True, exclusive=True, group="usage")
    def _usage_worker(self) -> None:
        """One `claude -p /usage` per account, each behind its own cache."""
        results: dict[str, dict | None] = {}
        for account in self._accounts:
            path = usage.cache_path_for(account)
            credential = read_credential(account)
            stamp = login_stamp(credential)
            data = usage.read_cache(path, max_age=USAGE_REFRESH_SECONDS, login=stamp)
            if data is None and _can_fetch_usage(credential):
                with self._polling("usage"):
                    data = usage.fetch(account=account)
                if data is not None:
                    usage.write_cache({**data, "login": stamp}, path)
            results[account.label] = data
        self.call_from_thread(self._apply_usage, results)

    def _apply_usage(self, results: dict[str, dict | None]) -> None:
        self._usage_scanning = False
        for label, data in results.items():
            if data is None:
                continue  # keep whatever the header already shows for that account
            self._usage_entries[label] = data.get("entries", [])
        self._update_header()

    def _apply_refresh(
        self,
        sessions: list[Session],
        now: datetime,
        limits: dict[str, dict] | None = None,
    ) -> None:
        """Runs on the UI thread (via call_from_thread): apply the result of
        a background gather to the table and header. Must stay fast."""
        if self._own_tty is not None:
            sessions = [s for s in sessions if getattr(s, "tty", None) != self._own_tty]
        # Tabs beyond a window's first are that session's helper terminals
        # (a login, a log tail), not sessions of their own.
        sessions = [s for s in sessions if getattr(s, "tab_index", None) in (None, 1)]

        self.state_store.prune({s.session_id for s in sessions}, now)
        self._live_sessions = {s.session_id: s for s in sessions if not getattr(s, "is_shell", False)}
        self.rows = build_rows(sessions, now)
        self._check_head_jeeves_pending(sessions, now)
        self._row_keys = [r["session_id"] for r in self.rows]

        self._limits = limits or {}
        self._limits_now = now
        self._hal_remarks(sessions, now)
        self._ensure_head_jeeves()
        self._compact_head_jeeves(now)
        self._watch_reviews()

        try:
            self._fit_recap_column()
            self._redraw_table()
        except NoMatches:
            return  # the screen is already gone: a scan landing during shutdown

        self._scanning = False
        self._last_scan_at = now
        self._update_header()

    def _hal_remarks(self, sessions: list[Session], now: datetime) -> None:
        if self._voice_mode == hal.VOICE_OFF:
            return
        try:
            lines = hal.remarks(self._hal, sessions, self._limits, now)
        except Exception:  # noqa: BLE001 -- a remark must never take the TUI down
            log.warning("HAL remarks failed", exc_info=True)
            return
        for line in lines:
            self.notify(line, title=voice.SHIP_NAME, timeout=12)
        if self._head_jeeves:
            for session_id in self._hal.newly_heated:
                session = self._live_sessions.get(session_id)
                if session is not None:
                    self._send_to_head_jeeves(f"/head-jeeves checkup {session.name} {session.session_id}")
            # what HAL just told the screen, Head Jeeves tells the phone
            for event in self._hal.events:
                self._send_to_head_jeeves(voice.head_jeeves_event(event.name, event.line, event.routine))

    # ---- Head Jeeves ---------------------------------------------------------

    def _head_jeeves_session(self) -> Session | None:
        """The live Head Jeeves session, searched across the full row set so
        an active filter never hides him."""
        for r in self.rows:
            if is_head_jeeves(r["session"]) or r["session"].session_id == self._head_jeeves_id:
                return r["session"]
        return None

    def _send_to_head_jeeves(self, command: str) -> bool:
        """True when the command reached him, or waits for his launch."""
        head = self._head_jeeves_session()
        if head is None:
            self._start_head_jeeves(command)
            return self._head_jeeves_pending is not None
        if not self._send_to_session(head, command):
            self.notify(voice.no_tab(), severity="warning")
            return False
        self._head_jeeves_sent_at = datetime.now()
        self.notify(voice.head_jeeves_sent(command))
        return True

    def _compact_head_jeeves(self, now: datetime) -> None:
        """One compact round (compact_step): when his context use has reached
        the threshold and he is idle, send HEAD_JEEVES_PRECOMPACT; once he has
        answered it, HEAD_JEEVES_COMPACT. A round he does not answer within
        HEAD_JEEVES_PRECOMPACT_LIMIT is dropped. Never while a launch is
        pending, and a round starts at most once per HEAD_JEEVES_COMPACT_EVERY."""
        if not self._head_jeeves or self._head_jeeves_pending is not None:
            return
        head = self._head_jeeves_session()
        if head is None:
            return
        step = compact_step(
            head, now, self._head_jeeves_compact_at, self._head_jeeves_compacted_at,
            self._head_jeeves_sent_at, self._head_jeeves_precompact_at,
        )
        if step == "give-up":
            self._head_jeeves_precompact_at = None
            self._head_jeeves_compacted_at = now
            log.warning("Head Jeeves did not answer the precompact in time; no compact this round")
            return
        if step is None:
            return
        command = HEAD_JEEVES_PRECOMPACT if step == "precompact" else HEAD_JEEVES_COMPACT
        if not self._send_to_session(head, command):
            self.notify(voice.no_tab(), severity="warning")
            return
        self._head_jeeves_sent_at = datetime.now()
        if step == "precompact":
            self._head_jeeves_precompact_at = now
            return
        self._head_jeeves_precompact_at = None
        self._head_jeeves_compacted_at = now
        self.notify(voice.head_jeeves_compacting(head.context_pct or 0), title=voice.SHIP_NAME)

    def _start_head_jeeves(self, follow_up: str) -> None:
        """No Head Jeeves session exists: launch one from the home repo (the
        same free-pane-or-new-window path as resume) and queue `follow_up`
        for _check_head_jeeves_pending to deliver once he is up idle. A
        launch already in flight just gets its queued command replaced."""
        if self._head_jeeves_pending is not None:
            self._head_jeeves_pending["follow_up"] = follow_up
            return
        account = self._head_jeeves_account()
        # --remote-control bridges him to the Claude app on the phone. The
        # flag, not remoteControlAtStartup in settings.json: that setting
        # bridges every session of the account, and his account is the one
        # every other session runs on too (2026-11-07).
        args = head_jeeves_args(self._head_jeeves_model)
        command = self._claude_command(account, self._open_default_dir(None), args)
        launched_at = datetime.now()
        ok, _used_pane = self._dispatch_command(self._free_shell_sessions(), command)
        if not ok:
            self.notify(voice.no_tab(), severity="warning")
            return
        self._head_jeeves_pending = {"follow_up": follow_up, "launched_at": launched_at}
        self.notify(voice.head_jeeves_starting(), title=voice.SHIP_NAME)

    def _head_jeeves_account(self) -> Account:
        return by_label(self._accounts, self._head_jeeves_account_label) or self._accounts[0]

    def _check_head_jeeves_pending(self, sessions: list[Session], now: datetime) -> None:
        """While a launch is pending: look for a session that appeared after
        it, idle, in the home repo; name it if `-n` did not stick; prime it
        with a bare /head-jeeves, then deliver the queued command."""
        pending = self._head_jeeves_pending
        if pending is None:
            return
        if now - pending["launched_at"] > HEAD_JEEVES_LAUNCH_TIMEOUT:
            self._head_jeeves_pending = None
            self.notify(voice.head_jeeves_late(), severity="warning")
            return
        home = self._open_default_dir(None)
        label = self._head_jeeves_account().label
        candidate = next(
            (
                s for s in sessions
                if not s.is_shell and s.account == label and s.started_at > pending["launched_at"]
                and s.cwd == home and s.status == "idle"
            ),
            None,
        )
        if candidate is None:
            return
        self._head_jeeves_pending = None
        self._head_jeeves_id = candidate.session_id
        if not is_head_jeeves(candidate):
            self._send_to_session(candidate, f"/rename {HEAD_JEEVES_NAME}")
        self._send_to_session(candidate, "/head-jeeves")
        if pending["follow_up"] == "/head-jeeves":
            return  # nothing queued beyond reporting for duty
        if not self._send_to_session(candidate, pending["follow_up"]):
            self.notify(voice.no_tab(), severity="warning")
            return
        self._head_jeeves_sent_at = datetime.now()
        self.notify(voice.head_jeeves_sent(pending["follow_up"]))

    def _ensure_head_jeeves(self) -> None:
        """Start Head Jeeves when he is wanted and not up, with nothing
        queued but his own report for duty; events find him there. A launch
        already pending keeps whatever it has queued. Runs only after a scan
        has landed, so a scan with no Claude session at all (every terminal
        at a shell prompt) still starts him."""
        if not self._head_jeeves or self._head_jeeves_pending is not None:
            return
        if self._head_jeeves_session() is None:
            self._start_head_jeeves("/head-jeeves")

    def _watch_reviews(self) -> None:
        """Toast each review file Head Jeeves wrote since the last look. The
        first look only sets the baseline."""
        current = reviewer.newest_files(self._reviews_dir)
        previous = self._reviews_seen
        self._reviews_seen = current
        if previous is None:
            return
        by_id = {s.session_id: s for s in self._live_sessions.values()}
        for name, mtime in sorted(current.items(), key=lambda item: item[1]):
            if previous.get(name) == mtime:
                continue
            session_id = name.rsplit("-", 1)[0]
            session = by_id.get(session_id)
            title = session.title if session is not None else session_id[:8]
            self.notify(voice.review_ready(name, title), title=voice.SHIP_NAME, timeout=15)

    def action_view_review(self) -> None:
        session = self._selected_session()
        if session is None or not self._require_claude_session(session, "Review"):
            return
        path = reviewer.latest(session.session_id, self._reviews_dir)
        if path is None:
            self.notify(voice.review_none(session.title), severity="warning")
            return
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            self.notify(voice.review_failed(session.title), severity="error")
            return
        self.push_screen(ReviewScreen(text, path))


    def _cursor_row_after_redraw(self, previous_key: str | None, previous_index: int | None) -> int | None:
        """Where the cursor goes once the rows have been rebuilt: the same
        session id, else the same index (clamped) so a vanished row never
        throws the cursor back to the top."""
        if previous_key and previous_key in self._row_keys:
            return self._row_keys.index(previous_key)
        if previous_index is not None and self._row_keys:
            return min(previous_index, len(self._row_keys) - 1)
        return None

    def _redraw_table(self) -> None:
        """Redraw #table from self.rows, restoring the cursor by session id
        when the previously highlighted row is still listed (see
        _cursor_row_after_redraw for the fallbacks). The previous keys are
        read before the rows were rebuilt, so they come from the table."""
        table = self.query_one("#table", DataTable)
        previous_key = None
        previous_index = table.cursor_row
        if table.cursor_row is not None and 0 <= table.cursor_row < table.row_count:
            previous_key = str(table.ordered_rows[table.cursor_row].key.value)

        table.clear()
        for r in self.rows:
            table.add_row(
                r["new"], r["state"], r["age"], r["ctx"], r["model"], r["account"], r["remote"], r["mood"], r["dir"], r["repos"], r["wait"],
                r["title"], r["recap"], r["parked"], r["win"],
                key=r["session_id"],
            )

        target = self._cursor_row_after_redraw(previous_key, previous_index)
        if target is not None:
            table.move_cursor(row=target)
        self._update_detail()
        self._refresh_transcript()

    def _set_column_width(self, key, width: int) -> None:
        """auto_width has to go off too: with it on, a long cell widens the
        column past the fixed width and pushes the last columns off screen."""
        column = self.query_one("#table", DataTable).columns[key]
        column.auto_width = False
        column.width = width
        column.content_width = width

    def _fit_recap_column(self) -> None:
        table = self.query_one("#table", DataTable)
        if not self._col_keys:
            return
        fixed = sum(w for w in COLUMN_WIDTHS if w)
        padding = 2 * len(COLUMN_WIDTHS)
        available = max(RECAP_MIN_WIDTH, table.size.width - fixed - padding)
        self._set_column_width(self._col_keys[RECAP_COLUMN], available)
        table.refresh()

    def on_resize(self, event) -> None:
        self._fit_recap_column()

    def _quota_segments(self) -> list:
        """One quota group per account, the account's label in front of it
        when there is more than one account; an account nothing is known
        about yet shows no group."""
        segments: list = []
        for account in self._accounts:
            limits = self._limits.get(account.label) or {}
            group = voice.limits_segments(
                limits.get("five_pct"),
                limits.get("five_resets_at"),
                limits.get("week_pct"),
                limits.get("week_resets_at"),
                self._limits_now,
                self._usage_entries.get(account.label),
            )
            if not group:
                continue
            if segments:
                segments.append((ACCOUNT_SEPARATOR, None))
            if len(self._accounts) > 1:
                segments.append((f"{account.label} ", ACCOUNT_TONE))
            segments.extend(group)
        return segments

    def _update_header(self) -> None:
        quota_segments = self._quota_segments()
        ship_segments = voice.ship_segments()
        scan_text = voice.scan_status(self._scanning, self._last_scan_at)
        # app.title stays the one-string version of the whole bar, which the
        # split widget no longer renders as one run
        title_parts = ["".join(content for content, _ in ship_segments)]
        if quota_segments:
            title_parts.append("".join(content for content, _ in quota_segments))
        self.title = "  ·  ".join(title_parts)
        self.sub_title = scan_text
        header = self.query_one(PodbayHeader)
        header.update_ship(_header_text(ship_segments))
        header.update_quotas(_header_text(quota_segments))
        header.update_clock(scan_text)

    def _selected_session(self) -> Session | None:
        """The highlighted row's session."""
        table = self.query_one("#table", DataTable)
        if table.row_count == 0 or table.cursor_row is None:
            return None
        if table.cursor_row >= len(self.rows):
            return None
        return self.rows[table.cursor_row]["session"]

    def _update_detail(self) -> None:
        try:
            detail = self.query_one("#detail", Static)
        except NoMatches:
            return  # the screen is already gone
        session = self._selected_session()
        if session is None:
            detail.update("(no sessions)")
            return
        detail.update(_detail_text(session, datetime.now()))

    def _refresh_transcript(self, force: bool = False) -> None:
        """Redraw the transcript pane for the highlighted session, re-parsing
        its transcript only when the file's mtime/size changed since the
        last read (or the selection moved to a different session)."""
        try:
            body = self.query_one("#transcript-body", Static)
        except NoMatches:
            return  # the screen is already gone
        session = self._selected_session()
        if session is None:
            self._last_transcript_session = None
            body.update("(no sessions)")
            return

        if getattr(session, "is_shell", False):
            self._refresh_shell_pane(session, body)
            return

        account = by_label(self._accounts, session.account) or self._accounts[0]
        path = sources.transcript_path_for(session.cwd, session.session_id, account.projects_dir)
        if path is None:
            self._last_transcript_session = session.session_id
            body.update("(no transcript)")
            return

        try:
            stat = path.stat()
        except OSError:
            self._last_transcript_session = session.session_id
            body.update("(no transcript)")
            return

        changed_session = session.session_id != self._last_transcript_session
        cached = self._transcript_cache.get(session.session_id)
        unchanged_file = cached is not None and cached[0] == stat.st_mtime and cached[1] == stat.st_size

        if not force and not changed_session and unchanged_file:
            return  # nothing new; leave the pane (and any manual scroll) alone

        if unchanged_file:
            entries = cached[2]
        else:
            entries = sources.read_conversation(path, TRANSCRIPT_LIMIT)
            self._transcript_cache[session.session_id] = (stat.st_mtime, stat.st_size, entries)

        self._last_transcript_session = session.session_id

        scroller = self.query_one("#transcript", VerticalScroll)
        if self.focused is scroller and session.unread:
            self._mark_seen(session)  # reading the pane as the answer lands
        at_bottom = scroller.scroll_y >= scroller.max_scroll_y - 1
        body.update(_render_transcript(entries))
        if changed_session or at_bottom:
            scroller.scroll_end(animate=False)

    def _refresh_shell_pane(self, session: Session, body: Static) -> None:
        """No transcript file for a shell row -- show its on-screen text as
        plain text instead. Reading a terminal costs ~250ms of blocking
        AppleScript, so a cached copy is drawn at once and the read itself
        happens on a thread, only once the cursor stops on this row."""
        changed_session = session.session_id != self._last_transcript_session
        self._last_transcript_session = session.session_id
        tty = session.tty

        cached = self._shell_text_cache.get(tty) if tty else None
        fresh = cached is not None and (time.monotonic() - cached[0]) < SHELL_TEXT_TTL
        self._draw_shell_text(body, cached[1] if cached else None, changed_session)

        if self._shell_read_timer is not None:
            self._shell_read_timer.stop()
            self._shell_read_timer = None
        if tty and not fresh:
            self._shell_read_timer = self.set_timer(
                SHELL_READ_DEBOUNCE, lambda: self._read_shell_text(tty, session.session_id)
            )

    def _draw_shell_text(self, body: Static, text: str | None, changed_session: bool) -> None:
        scroller = self.query_one("#transcript", VerticalScroll)
        at_bottom = scroller.scroll_y >= scroller.max_scroll_y - 1
        body.update(Text(text) if text else Text("(reading...)" if text is None else "(no output)"))
        if changed_session or at_bottom:
            scroller.scroll_end(animate=False)

    @work(thread=True, exclusive=True, group="shell-read")
    def _read_shell_text(self, tty: str, session_id: str) -> None:
        text = iterm_mod.read_session_text(tty) or ""
        self.call_from_thread(self._apply_shell_text, tty, session_id, text)

    def _apply_shell_text(self, tty: str, session_id: str, text: str) -> None:
        self._shell_text_cache[tty] = (time.monotonic(), text)
        if session_id != self._last_transcript_session:
            return  # the cursor moved on while we were reading
        self._draw_shell_text(self.query_one("#transcript-body", Static), text, False)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._update_detail()
        self._refresh_transcript()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_focus_selected()

    def _mark_seen(self, session: Session) -> None:
        """You are looking at this session now: clear its unread marker in
        the table at once, and persist so the next scan agrees."""
        now = datetime.now()
        session.seen_at = now
        self.state_store.set_seen(session.session_id, now)
        table = self.query_one("#table", DataTable)
        try:
            table.update_cell(session.session_id, self._col_keys[0], "")
        except Exception:
            pass  # row vanished between selection and click; the next scan redraws

    def action_focus_selected(self) -> None:
        # The only place podbay switches to iTerm2, and only on an explicit
        # Enter. Nothing else (open, resume, refresh) may call focus_tty.
        session = self._selected_session()
        if session is None:
            return
        self._mark_seen(session)
        tty = iterm_mod.get_tty_for_pid(session.pid)
        if not tty or not iterm_mod.focus_tty(tty):
            self.notify(voice.no_tab(), severity="warning")

    def _require_claude_session(self, session: Session | None, action_label: str) -> bool:
        """A plain-shell row has no Claude session state. False means the
        caller already notified."""
        if session is not None and getattr(session, "is_shell", False):
            self.notify(f"{action_label}: no Claude session on this row", severity="warning")
            return False
        return True

    def action_toggle_transcript(self) -> None:
        transcript = self.query_one("#transcript", VerticalScroll)
        if self.focused is transcript:
            self.query_one("#table", DataTable).focus()
        else:
            transcript.focus()

    def on_descendant_focus(self, event) -> None:
        """Any way into the chat-log pane (t key, click, tab) counts as
        looking at the highlighted session."""
        transcript = self.query_one("#transcript", VerticalScroll)
        if event.widget is transcript or transcript in event.widget.ancestors:
            session = self._selected_session()
            if session is not None and session.unread:
                self._mark_seen(session)

    def action_focus_table(self) -> None:
        self.query_one("#table", DataTable).focus()

    def action_escape_pressed(self) -> None:
        self.action_focus_table()

    def action_park(self) -> None:
        session = self._selected_session()
        if session is None:
            return
        if not self._require_claude_session(session, "Park"):
            return

        def handle_result(value: str | None) -> None:
            if not value:
                return
            try:
                when = parse_when(value)
            except ParseError:
                self.notify(voice.parse_error(), severity="error")
                return
            self.state_store.set_parked(session.session_id, when)
            self.notify(voice.park_ok(when))
            self.trigger_refresh()

        self.push_screen(
            PromptScreen("Park until (+2h, today 14, tomorrow 9, fri 14, 2026-09-12 09:00, ...):", glyph=glyphs.PARK), handle_result
        )

    def action_unpark(self) -> None:
        session = self._selected_session()
        if session is None:
            return
        if not self._require_claude_session(session, "Unpark"):
            return
        self.state_store.set_parked(session.session_id, None)
        self.trigger_refresh()

    def _send_to_session(self, session: Session, text: str) -> bool:
        """Write text into the session's tab via iTerm2: a shell row already
        carries its own tty from the iTerm2 join, a Claude row's tty comes
        from its pid. What podbay types into Head Jeeves and into the
        session it primes as him."""
        is_shell = getattr(session, "is_shell", False)
        tty = session.tty if is_shell else iterm_mod.get_tty_for_pid(session.pid)
        return bool(tty) and iterm_mod.send_text(tty, text)

    def action_message(self) -> None:
        """A Claude row goes through get_tty_for_pid (session.pid); a plain
        shell already carries its own tty from the iTerm2 join."""
        session = self._selected_session()
        if session is None:
            return
        is_shell = getattr(session, "is_shell", False)

        def handle_result(value: str | None) -> None:
            if not value:
                return
            if not self._send_to_session(session, value):
                self.notify(voice.no_tab(), severity="warning")
                return
            self.notify(voice.message_sent(session.title))

        target = f"shell {session.title} ({session.cwd or session.tty})" if is_shell else session.title
        self.push_screen(PromptScreen(f"Message to {target}:", glyph=glyphs.MESSAGE), handle_result)

    def action_message_head_jeeves(self) -> None:
        head = self._head_jeeves_session()
        if head is None:
            self.notify("Head Jeeves is not running.", severity="warning")
            return

        def handle_result(value: str | None) -> None:
            if not value:
                return
            if not self._send_to_session(head, value):
                self.notify(voice.no_tab(), severity="warning")
                return
            self.notify(voice.message_sent(head.title))

        self.push_screen(PromptScreen("Message to Head Jeeves:", glyph=glyphs.HEAD_JEEVES), handle_result)

    def action_open_session(self) -> None:
        """Ask which repo, then which account (with more than one), then
        start claude for it the way `podbay open` does: in a free terminal
        or a new window, launched from the home base."""
        session = self._selected_session()
        initial = session.cwd if session is not None and session.cwd else str(sources.REPOS_DIR) + os.sep

        def handle_account(directory: str, picked: tuple[Account, str | None] | None) -> None:
            if picked is None:
                return
            account, model = picked
            self.notify(voice.opening(directory))
            self._open_worker(directory, account.label, model)

        def handle_result(value: str | None) -> None:
            if not (value or "").strip():
                return
            directory = open_directory(value)
            if directory is None:
                self.notify(voice.no_directory(value.strip()), severity="warning")
                return
            entries = _quota_entries(self._accounts, fetch=False)
            if len(self._accounts) == 1:
                handle_account(directory, (self._accounts[0], quota.best_model(entries, self._accounts[0].label, config.never_suggest_models())))
                return
            pick = quota.suggest(entries, quota.MODELS[0], config.never_suggest_models())
            self.push_screen(
                AccountScreen(self._accounts, entries, pick["account"] if pick else None, self._live_counts()),
                lambda picked: handle_account(directory, picked),
            )

        self.push_screen(PromptScreen("Open a session for the repo:", initial=initial, glyph=glyphs.OPEN), handle_result)

    def _live_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            session = row["session"]
            if not getattr(session, "is_shell", False):
                counts[session.account] = counts.get(session.account, 0) + 1
        return counts

    @work(thread=True, group="open")
    def _open_worker(self, directory: str, account: str, model: str | None) -> None:
        """Runs `podbay open` as a child process: it waits until claude is
        up, which takes far longer than a keypress may block."""
        args = ["open", directory, "--account", account]
        if model:
            args += ["--model", model]
        with self._polling(f"open {directory}"):
            result = subprocess.run(
                [sys.executable, "-c", "from podbay.app import main; main()", *args],
                capture_output=True, text=True,
            )
        lines = [line for line in (result.stdout + result.stderr).splitlines() if line.strip()]
        if result.returncode == 0:
            self.call_from_thread(self.notify, lines[-1] if lines else voice.opening(directory))
            self.call_from_thread(self.trigger_refresh)
        else:
            failure = next((line for line in result.stderr.splitlines() if line.strip()), voice.open_failed_short(directory))
            self.call_from_thread(self.notify, failure, severity="warning")

    def notify(self, message, *args, **kwargs) -> None:
        self._record_notification(kwargs.get("severity") or "information", str(message))
        super().notify(message, *args, **kwargs)

    def _record_notification(self, kind: str, text: str) -> None:
        now = datetime.now()
        self._notification_log.append((now, kind, text))
        if self._notifications_path is not None:
            notifications.record(self._notifications_path, now, kind, text)

    def _notification_history(self, now: datetime) -> list[tuple[datetime, str, str]]:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if self._notifications_path is not None:
            return notifications.read_since(self._notifications_path, midnight)
        return sorted((e for e in self._notification_log if e[0] >= midnight), key=lambda e: e[0], reverse=True)

    def action_history(self) -> None:
        self.push_screen(HistoryScreen(self._notification_history(datetime.now())))

    def action_refresh(self) -> None:
        self.trigger_refresh()

    def _free_shell_sessions(self) -> list[Session]:
        """Listed terminals sitting at an empty shell prompt, in table order,
        the highlighted one first. A new window is a last resort: the point is
        to fill the terminals that are already open."""
        busy = sources.busy_ttys() | sources.screen_ttys()
        free = [
            row["session"]
            for row in self.rows
            if getattr(row["session"], "is_shell", False)
            and getattr(row["session"], "tty", None)
            and row["session"].tty not in busy
            and iterm_mod.at_empty_prompt(row["session"].tty)
        ]
        highlighted = self._selected_session()
        if highlighted is not None and highlighted in free:
            free.remove(highlighted)
            free.insert(0, highlighted)
        return free

    def _dispatch_command(self, pool: list[Session], command: str) -> tuple[bool, bool]:
        """Run `command` in the next free shell pane in `pool` (popped, so
        repeated calls advance through it), or open a new iTerm2 window when
        the pool is empty. Returns (success, used_pane); a pane target is
        never retried as a new window on failure."""
        if pool:
            target = pool.pop(0)
            return iterm_mod.send_text(target.tty, command), True
        return bool(iterm_mod.open_window(command=command)), False

    def _claude_command(self, account: Account, directory: str, args: str = "") -> str:
        prefix = account.command_prefix()
        tail = f" {args}" if args else ""
        return f"cd {shlex.quote(os.path.expanduser(directory))} && {prefix}claude{tail}"

    @staticmethod
    def _open_default_dir(session: Session | None) -> str:
        """Where a new claude starts: the home-base repo (`podbay config
        home-repo`) when there is one and it exists on disk, since every
        session is launched from there; else the highlighted session's
        directory; else home."""
        if HOME_BASE:
            home_base = sources.REPOS_DIR / HOME_BASE
            if home_base.is_dir():
                return str(home_base)
        if session is not None and session.cwd:
            return session.cwd
        return os.path.expanduser("~")


def _plain(value: Text | str) -> str:
    """build_rows may hand back Rich Text cells (HAL row styling); the CLI
    just wants their plain text."""
    return value.plain if isinstance(value, Text) else value


def cmd_list() -> None:
    state_store = StateStore()
    iterm_lister = iterm_mod.ItermLister()
    now = datetime.now()
    sessions = sources.gather_sessions(state_store, iterm_lister)
    state_store.prune({s.session_id for s in sessions}, now)
    rows = build_rows(sessions, now)

    header = (
        f"  {'STATE':<12} {'AGE':>5} {'CTX':>4}  {'MODEL':<10} {'ACCT':<8} RC {'DIR':<22} {'TITLE':<40} "
        f"{'PARKED':<12} {'#':>4} RECAP"
    )
    print(header)
    for r in rows:
        new = _plain(r["new"]) or " "
        state = _plain(r["state"])
        age = _plain(r["age"])
        ctx = _plain(r["ctx"])
        model = _plain(r["model"])[:10]
        account = _plain(r["account"])[:8]
        remote = _plain(r["remote"]) or " "
        directory = _plain(r["dir"])[:22]
        title = _plain(r["title"])[:40]
        parked = _plain(r["parked"])
        recap = _plain(r["recap"])
        win = _plain(r["win"])
        print(
            f"{new} {state:<12} {age:>5} {ctx:>4}  {model:<10} {account:<8} {remote}  {directory:<22} {title:<40} "
            f"{parked:<12} {win:>4} {recap}"
        )


def _find_session(target: str) -> Session | None:
    """See model.find_session: name, pid, id, terminal number, repo or a
    fragment of the title."""
    state_store = StateStore()
    iterm_lister = iterm_mod.ItermLister()
    return find_session(sources.gather_sessions(state_store, iterm_lister), target)


PROMPTS_DIR = STATE_PATH.parent / "prompts"
PROMPT_KEEP = timedelta(days=7)
OPEN_WAIT_SECONDS = 180
OPEN_POLL_SECONDS = 5


def _write_prompt_file(prompt: str, directory: Path = PROMPTS_DIR) -> Path:
    """The first prompt goes to claude through a file: typed terminal input
    is cut at 1024 bytes (MAX_CANON), which once left a long prompt's
    closing quote off and the shell waiting at a continuation line. Files
    older than a week are dropped on the way."""
    directory.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - PROMPT_KEEP.total_seconds()
    for old in directory.glob("*.txt"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    path = directory / f"{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.txt"
    path.write_text(prompt)
    return path


def open_command(
    account: Account, launch_dir: str, name: str | None, prompt_file: Path | None, model: str | None = None,
    add_dir: str | None = None,
) -> str:
    """The short line typed into the shell: the prompt is read from its
    file by the shell, never typed. `model` goes to claude as --model (an
    alias such as fable, opus or sonnet, or a full model id). `add_dir` is
    the target repo when the session starts in another directory: it goes
    to claude as --add-dir, so reads there need no permission dialog."""
    args = [f"-n {shlex.quote(name)}"] if name else []
    if add_dir and os.path.realpath(add_dir) != os.path.realpath(launch_dir):
        args.append(f"--add-dir {shlex.quote(add_dir)}")
    if model:
        args.append(f"--model {shlex.quote(model)}")
    if prompt_file is not None:
        args.append(f'"$(cat {shlex.quote(str(prompt_file))})"')
    tail = f" {' '.join(args)}" if args else ""
    return f"cd {shlex.quote(launch_dir)} && {account.command_prefix()}claude{tail}"


def open_directory(value: str) -> str | None:
    """What the open prompt typed, as a directory: a bare name is a repo
    under the repos directory, a path is taken as it is. None when it is
    empty or not a directory."""
    value = value.strip()
    if not value:
        return None
    path = Path(os.path.expanduser(value))
    if not path.is_absolute() and "/" not in value:
        path = sources.REPOS_DIR / value
    return str(path.resolve()) if path.is_dir() else None


def open_launch(directory: str, prompt: str) -> tuple[str, str]:
    """Every session starts in the home base (`podbay config home-repo`)
    when there is one; the repo it is for goes into its first prompt.
    Every first prompt ends with the rule on where questions go.
    Returns (launch directory, prompt)."""
    target = os.path.abspath(os.path.expanduser(directory))
    home = sources.REPOS_DIR / HOME_BASE if HOME_BASE else None
    launch = target
    parts = [prompt] if prompt else []
    if home is not None and home.is_dir() and Path(target) != home:
        launch = str(home)
        parts.insert(0, voice.open_target(target))
    parts.append(voice.open_rules())
    return launch, "\n\n".join(parts)


def _ancestor_pids(pid: int, limit: int = 30) -> list[int]:
    """`pid`'s parent, its parent, and so on up to launchd."""
    chain: list[int] = []
    while pid > 1 and len(chain) < limit:
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=2).stdout
            pid = int(out.strip())
        except (subprocess.SubprocessError, OSError, ValueError):
            break
        chain.append(pid)
    return chain


def _calling_session(sessions: list[Session], ancestors: list[int]) -> Session | None:
    """The Claude session this podbay process runs under: the first
    ancestor that is a live session's pid. None from a plain shell."""
    by_pid = {s.pid: s for s in sessions if not s.is_shell}
    return next((by_pid[pid] for pid in ancestors if pid in by_pid), None)


def _new_session_on(tty: str, before: set[str]) -> Session | None:
    sessions = sources.gather_sessions(StateStore(), iterm_mod.ItermLister())
    return next((s for s in sessions if not s.is_shell and s.tty == tty and s.session_id not in before), None)


def screen_shows_claude(screen: str, account_label: str, name: str | None) -> bool:
    """True when the screen carries Claude's own status line (`[label] ...
    ctx:N%`) or its session name bar. Both stay on screen when a busy first
    turn has scrolled the banner away. The typed command line, which holds
    `--name`, does not count as a name bar."""
    if re.search(rf"\[{re.escape(account_label)}\].*ctx:\d+%", screen):
        return True
    if name:
        return any(name in line and "--name" not in line for line in screen.splitlines())
    return False


def _wait_for_claude(
    tty: str, before: set[str], marker: str | None, wait: int, launch_dir: str,
    account_label: str = "", name: str | None = None,
) -> str | None:
    """None once a new Claude session sits on `tty` in the registry, or the
    screen shows the Claude banner below the typed command (`marker` is
    text unique to that command). Otherwise the reason it is not up:
    "blocked" (the screen waits for an answer, such as the trust dialog),
    "wrong_dir" (the registry has the session in another directory than
    `launch_dir`) or "timeout". A slow machine takes over a minute to
    register a new session."""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(OPEN_POLL_SECONDS)
        started = _new_session_on(tty, before)
        if started is not None:
            same = started.cwd and os.path.realpath(started.cwd) == os.path.realpath(launch_dir)
            return None if same or not started.cwd else "wrong_dir"
        screen = iterm_mod.read_session_text(tty, max_lines=60) or ""
        if iterm_mod.screen_waits_for_input(screen):
            return "blocked"
        if marker and marker in screen and "Claude Code" in screen.rsplit(marker, 1)[1]:
            return None
        if account_label and screen_shows_claude(screen, account_label, name):
            return None
    return "timeout"


# After the banner shows, the registry can take a while longer to list the
# session; this long podbay keeps looking for its id to record.
REGISTER_WAIT_SECONDS = 30


def _record_session_id(tty: str, before: set[str], opened_at: datetime) -> None:
    deadline = time.monotonic() + REGISTER_WAIT_SECONDS
    while True:
        started = _new_session_on(tty, before)
        if started is not None:
            opened_mod.set_session(tty, opened_at, started.session_id)
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(OPEN_POLL_SECONDS)


def _protected_ttys(sessions: list[Session]) -> set[str]:
    """Terminals podbay open and close must leave alone: the ones running
    the podbay screen, Head Jeeves, and the one this command itself runs
    in (or its caller's, found through the parent chain)."""
    protected = sources.screen_ttys()
    protected |= {s.tty for s in sessions if s.tty and is_head_jeeves(s)}
    chain = [os.getpid(), *_ancestor_pids(os.getpid())]
    protected |= set(iterm_mod.get_ttys_for_pids(chain).values())
    return protected


def cmd_open(
    directory: str, account_label: str | None, name: str | None, prompt: str,
    wait: int = OPEN_WAIT_SECONDS, model: str | None = None,
) -> None:
    """Start claude in the first terminal sitting at an empty shell prompt,
    or in a new window, and wait until it is up; prints where, or the
    screen's tail and exits 1 when it never came up."""
    starved = machine_mod.memory_critical()
    if starved is not None:
        print(voice.open_refused_memory(starved.get("mem_free_mb")), file=sys.stderr)
        sys.exit(1)
    accounts = discover()
    if account_label in REMOVED_LABELS:
        print(removed_message(account_label), file=sys.stderr)
        sys.exit(1)
    account = by_label(accounts, account_label)
    if account is None:
        print(f"no account {account_label!r}; known: {', '.join(a.label for a in accounts)}", file=sys.stderr)
        sys.exit(1)
    if logged_in(account) is False:
        print(voice.open_refused_logged_out(account.label), file=sys.stderr)
        sys.exit(1)
    launch_dir, prompt = open_launch(directory, prompt)
    prompt_file = _write_prompt_file(prompt) if prompt else None
    target_dir = os.path.abspath(os.path.expanduser(directory))
    command = open_command(account, launch_dir, name, prompt_file, model, add_dir=target_dir)
    sessions = sources.gather_sessions(StateStore(), iterm_mod.ItermLister())
    before = {s.session_id for s in sessions if not s.is_shell}
    busy = sources.busy_ttys()
    protected = _protected_ttys(sessions)
    candidates = [s for s in sessions if s.is_shell and s.tty and s.tty not in busy and s.tty not in protected]
    target = next((s for s in candidates if iterm_mod.at_empty_prompt(s.tty)), None)
    if target is not None:
        if iterm_mod.send_text_retrying(target.tty, command) != "sent":
            print(voice.open_type_failed(machine_mod.overloaded_now()), file=sys.stderr)
            sys.exit(1)
        tty, where = target.tty, f"terminal #{target.terminal or '?'} ({target.tty})"
        created = False
    else:
        try:
            opened = iterm_mod.open_window_checked(command=command)
        except (subprocess.SubprocessError, OSError) as exc:
            timed_out = isinstance(exc, iterm_mod.ItermBusy) and not isinstance(exc, iterm_mod.GateBusy)
            print(voice.open_window_failed(machine_mod.overloaded_now(), timed_out), file=sys.stderr)
            sys.exit(1)
        if not opened[1]:
            print(voice.open_window_failed(machine_mod.overloaded_now(), False), file=sys.stderr)
            sys.exit(1)
        tty, where = opened[1], f"a new window ({opened[1]})"
        created = True
    caller = _calling_session(sessions, _ancestor_pids(os.getpid()))
    opened_at = datetime.now()
    opened_mod.record(tty, name, caller.name if caller else None, opened_at, prompt=prompt, model=model, directory=target_dir)
    if wait <= 0:
        print(f"typed into {where} as {account.label}{voice.model_note(model)}: {launch_dir}")
        return
    print(f"waiting up to {wait} s for claude in {where}", flush=True)
    # A new window runs the command as its session command, so the screen
    # never shows the typed line the marker looks for.
    marker = prompt_file.name if prompt_file and not created else None
    try:
        problem = _wait_for_claude(tty, before, marker, wait, launch_dir, account.label, name)
    except BaseException:
        # An interrupt or a crash while waiting must not leave the window it
        # was waiting on behind.
        if created:
            iterm_mod.close_tty(tty)
        raise
    if problem is None:
        print(voice.open_started(where, account.label, launch_dir, model), flush=True)
        _record_session_id(tty, before, opened_at)
        return
    screen = iterm_mod.read_session_text(tty, max_lines=60) or ""
    if problem == "blocked":
        message = voice.open_blocked(where)
    elif problem == "wrong_dir":
        started = _new_session_on(tty, before)
        message = voice.open_wrong_dir(where, launch_dir, started.cwd if started else "another directory")
    else:
        message = voice.open_failed(where, wait)
    print(message, file=sys.stderr)
    tail = [line for line in screen.splitlines() if line.strip()][-15:]
    print("\n".join(tail) or "(nothing readable)", file=sys.stderr)
    if created:
        # A window this call made and could not use is not left behind.
        iterm_mod.close_tty(tty)
    sys.exit(1)


SNAPSHOT_PATH = Path.home() / ".local" / "state" / "podbay" / "mobile" / "state.json"


def gather_snapshot(now: datetime | None = None) -> dict:
    """The phone app's state (snapshot.py) from the live inventory, the
    headlines, the quota windows and the machine. Several seconds of work:
    the screen calls it on a worker thread."""
    snapshots = sources.read_status_snapshots()
    lister = iterm_mod.ItermLister()
    sessions = sources.gather_sessions(StateStore(), lister, status_snapshots=snapshots)
    accounts = discover()
    payload = inventory_payload(sessions, set(), lister.empty_windows(), logged_out_labels(accounts), login_deadlines(accounts),
                                busy=sources.busy_ttys())
    payload["mac"] = machine_mod.mac_name()
    headlines, _problem = board.load_headlines()
    health = machine_mod.snapshot()
    health["overloaded"] = machine_mod.overload_reason(health)
    cron_dir = config.mobile_setting("mobile_cron_dir")
    remote_pushes = snapshot_mod.read_pushes_table(config.mobile_setting("mobile_pushes_table"))
    push_entries = snapshot_mod.read_pushes_file(config.mobile_setting("mobile_pushes_file")) + remote_pushes
    return snapshot_mod.build(
        payload=payload,
        headlines=headlines,
        quota_payload=quota.payload(_quota_entries(accounts, fetch=False), config.never_suggest_models()),
        health=health,
        power=snapshot_mod.read_power(),
        docker_up=snapshot_mod.read_docker(),
        agents=snapshot_mod.read_agents(),
        crontab_text=snapshot_mod.read_crontab(),
        cron_dir=Path(cron_dir).expanduser() if cron_dir else None,
        runs_json=snapshot_mod.read_runs_json(config.mobile_setting("mobile_runs_file")),
        spend_json=snapshot_mod.read_spend_json(config.mobile_setting("mobile_spend_file")),
        releases_json=snapshot_mod.read_releases_json(config.mobile_setting("mobile_releases_file")),
        push_entries=push_entries,
        alarm_states=snapshot_mod.read_alarm_states(remote_pushes),
        repos=snapshot_mod.read_repos(sources.REPOS_DIR),
        sites=snapshot_mod.read_sites_stamp(config.mobile_setting("mobile_sites_file")),
        now=now,
    )


def write_snapshot(state: dict, path: Path) -> None:
    """state.json, atomically: the board screen and the upload read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, default=str))
    os.replace(tmp, path)


def cmd_snapshot(out: Path | None) -> None:
    """Write the phone app's state as JSON and print the path and a summary."""
    state = gather_snapshot()
    path = out or SNAPSHOT_PATH
    write_snapshot(state, path)
    sections = state["board"]["sections"]
    print(path)
    print(f"  {path.stat().st_size // 1024} KB · board " + ", ".join(f"{k} {len(v)}" for k, v in sections.items())
          + f" · {len(state['nightly']['jobs'])} nightly jobs · {len(state['accounts'])} accounts · {len(state['lines'])} lines")


def cmd_reply(msg_id: str, text: str, checked: bool = False) -> int:
    """Head Jeeves' answer to a message from the phone app. Refused, and
    nothing stored, when it is too long or has markdown
    (mobile.reply_problems). Held with a warning when it guesses
    (mobile.reply_hedges), unless `checked` says the words are meant."""
    problems = mobile_mod.reply_problems(text)
    if problems:
        for problem in problems:
            print(f"not sent: {problem}", file=sys.stderr)
        return 2
    hedges = mobile_mod.reply_hedges(text)
    if hedges and not checked:
        print(f"not sent: the reply guesses ({', '.join(hedges)}). Say what a test or a log showed, with its "
              "source, and the one next test. Send it with --checked only when the words are meant.", file=sys.stderr)
        return 3
    if mobile_mod.reply(mobile_mod.Store(), msg_id, text):
        print(f"replied to {msg_id}")
        return 0
    print(f"no message {msg_id}", file=sys.stderr)
    return 1


def cmd_say(text: str) -> int:
    """A line Head Jeeves writes to the phone app's thread himself."""
    if not text.strip():
        print("nothing to say", file=sys.stderr)
        return 1
    problems = mobile_mod.reply_problems(text)  # the same thread, the same limits as podbay reply
    if problems:
        for problem in problems:
            print(f"not sent: {problem}", file=sys.stderr)
        return 2
    try:
        msg_id = mobile_mod.say(mobile_mod.Store(), text)
    except Exception as exc:  # noqa: BLE001 -- one line for the agent, never a traceback
        print(f"not written: {exc}", file=sys.stderr)
        return 1
    print(f"said {msg_id}")
    return 0


def cmd_mobile(action: str) -> int:
    """podbay mobile passkey-allow | signout | audit (mobile.py)."""
    store = mobile_mod.Store()
    if action == "passkey-allow":
        until = mobile_mod.passkey_allow(store)
        print(f"The app may add a passkey until {datetime.fromtimestamp(until):%H:%M}. Open a reply sheet in the app and tap Add a passkey.")
    elif action == "signout":
        users, grants = mobile_mod.signout(store)
        print(f"Signed out {users} users and removed {grants} send grants. The app asks for a new sign-in.")
    elif action == "audit":
        lines = mobile_mod.audit_lines(store)
        print("\n".join(lines) if lines else "No requests in the last 7 days.")
    return 0


def cmd_excerpt(target: str, turns: int, last: bool = False, since_compact: bool = False) -> None:
    match = _find_session(target)
    if match is None or match.is_shell:
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)
    account = by_label(discover(), match.account)
    path = sources.transcript_path_for(match.cwd, match.session_id, account.projects_dir if account else sources.PROJECTS_DIR)
    if path is None:
        print(f"{target!r} has no transcript yet", file=sys.stderr)
        sys.exit(1)
    print(reviewer.excerpt(path, turns, last_agent=last, since_compact=since_compact))


def cmd_focus(target: str) -> None:
    match = _find_session(target)
    if match is None:
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)

    tty = iterm_mod.find_tty(match.pid)
    if not tty or not iterm_mod.focus_tty(tty):
        print(voice.iterm_tab_missing(target, f"pid {match.pid}", machine_mod.overloaded_now()), file=sys.stderr)
        sys.exit(1)


def cmd_send(target: str, text: str) -> None:
    """Type `text` into a session's tab. Run from inside a Claude session
    (Head Jeeves passing an order on), the text is recorded as the agent's,
    so the mood gauge does not read it as the user's."""
    _deliver(target, text)


def _deliver(target: str, text: str) -> tuple[Session, Session | None]:
    """cmd_send's work: the session `target` names, and the Claude session
    that ran this command (None from a plain shell). Exits 1 on failure."""
    sessions = sources.gather_sessions(StateStore(), iterm_mod.ItermLister())
    match = find_session(sessions, target)
    if match is None:
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)

    tty = iterm_mod.find_tty(match.pid)
    if not tty:
        print(f"{target!r} (pid {match.pid}) has no terminal: ps shows no tty for it", file=sys.stderr)
        sys.exit(1)
    transcript = _transcript_of(match)
    if transcript is not None and iterm_mod.screen_waits_for_input(iterm_mod.read_session_text(tty, max_lines=40)):
        transcript = None  # an answer to a dialog is a key, not a prompt
    since = datetime.now() - SUBMIT_SLACK
    caller = _calling_session(sessions, _ancestor_pids(os.getpid()))
    if _is_exit_order(text, caller):
        # Before the send, so the end is already known to be on purpose when
        # HAL sees the session go: no "has ended" event for Head Jeeves.
        opened_mod.record_closed(match.session_id, datetime.now())
    outcome = iterm_mod.send_text_retrying(tty, text)
    if outcome != "sent":
        reason = machine_mod.overloaded_now()
        detail = f"pid {match.pid}, {tty}"
        if outcome in ("busy", "timeout"):
            print(voice.iterm_unreachable(target, detail, reason, outcome == "timeout"), file=sys.stderr)
        else:
            print(voice.iterm_tab_missing(target, detail, reason), file=sys.stderr)
        sys.exit(1)
    if caller is not None:
        opened_mod.record_sent(match.session_id, text, caller.name or caller.session_id, datetime.now())
    if transcript is not None:
        submitted = _confirm_submitted(match.pid, tty, transcript, text, since)
        log.info("send to %s: %s", target, submitted)
        if submitted == STUCK:
            print(voice.send_stuck(target, f"pid {match.pid}, {tty}"), file=sys.stderr)
            sys.exit(1)
        if submitted != TAKEN:
            print(voice.send_unconfirmed(target, submitted), file=sys.stderr)
    return match, caller


def _is_exit_order(text: str, caller: Session | None) -> bool:
    """Head Jeeves quitting a session with /exit: its end is on purpose."""
    return caller is not None and is_head_jeeves(caller) and text.strip() == "/exit"


# podbay send checks that Claude Code took the text as a prompt: the
# transcript records it (sources.prompt_recorded). Until 2026-11-22 a send
# only typed, and an idle session's dim prompt suggestion, which a screen
# read shows like typed text, was taken for a send whose Enter got lost.
SUBMIT_WAIT = 10.0
SUBMIT_POLL = 0.5
SUBMIT_SLACK = timedelta(seconds=2)  # transcript clock vs ours
TAKEN = "taken"
TAKEN_ON_ENTER = "taken after a second Enter"
LEFT_BOX = "left the input box, not in the transcript yet"
NO_BOX = "not in the transcript yet, no input box on screen"
STUCK = "stuck in the input box"


def _transcript_of(session: Session) -> Path | None:
    """The Claude session's transcript file; None for a shell, or before
    the session has written one."""
    if session.is_shell or not session.session_id:
        return None
    account = by_label(discover(), session.account)
    if account is None:
        return None
    return sources.transcript_path_for(session.cwd or "", session.session_id, account.projects_dir)


def _prompt_taken(pid: int, transcript: Path, text: str, since: datetime, wait: float) -> bool:
    """Polls for `wait` seconds. A session that exits took its prompt (/exit)."""
    deadline = time.monotonic() + wait
    while True:
        if sources.prompt_recorded(transcript, text, since) or _pid_gone(pid, 0):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(SUBMIT_POLL)


def _confirm_submitted(pid: int, tty: str, transcript: Path, text: str, since: datetime) -> str:
    """Whether the session took `text` as a prompt. When it did not and the
    input box still holds the text, Enter once more and look again."""
    if _prompt_taken(pid, transcript, text, since, SUBMIT_WAIT):
        return TAKEN
    box = iterm_mod.input_box_text(iterm_mod.read_session_text(tty, max_lines=60))
    if box is None:
        return NO_BOX
    if not iterm_mod.box_holds(box, text):
        return LEFT_BOX
    log.warning("send: text still in the input box on %s, pressing Enter again", tty)
    iterm_mod.press_enter(tty)
    if _prompt_taken(pid, transcript, text, since, SUBMIT_WAIT):
        return TAKEN_ON_ENTER
    return STUCK


def cmd_screen(target: str, lines: int) -> None:
    """Print what the session's tab shows now: the dialog a permission
    prompt or menu leaves on screen, which the transcript does not hold."""
    match = _find_session(target)
    if match is None or match.is_shell:
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)
    tty = iterm_mod.find_tty(match.pid)
    text = iterm_mod.read_session_text(tty, max_lines=lines) if tty else None
    if text is None:
        print(voice.iterm_tab_missing(target, f"pid {match.pid}", machine_mod.overloaded_now()), file=sys.stderr)
        sys.exit(1)
    print(text)
    dialog = iterm_mod.dialog_on_screen(text)
    if dialog:
        print(voice.dialog_open(dialog, target), file=sys.stderr)
    box = iterm_mod.input_box_text(text)
    if box and not _typed_by_podbay(match.session_id, box):
        print(voice.screen_box_not_sent(box), file=sys.stderr)


TYPED_WITHIN = timedelta(days=1)


def _typed_by_podbay(session_id: str, box: str) -> bool:
    """Whether an agent's recent podbay send to the session matches `box`."""
    cutoff = datetime.now() - TYPED_WITHIN
    for entry in opened_mod.read_sent():
        try:
            at = datetime.fromisoformat(entry.get("sent_at", ""))
        except ValueError:
            continue
        if entry.get("session_id") == session_id and at >= cutoff and iterm_mod.box_holds(box, entry.get("text", "")):
            return True
    return False


def cmd_key(target: str, keys: list[str]) -> None:
    """Press keys in a session's tab: the way to answer a selection dialog
    that `podbay send` cannot (it types a prompt instead)."""
    match = _find_session(target)
    if match is None or match.is_shell:
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)
    tty = iterm_mod.find_tty(match.pid)
    try:
        found = bool(tty) and iterm_mod.press_keys(tty, keys)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    if not found:
        print(voice.iterm_tab_missing(target, f"pid {match.pid}", machine_mod.overloaded_now()), file=sys.stderr)
        sys.exit(1)
    print(f"pressed {' '.join(keys)} in {target}")


def cmd_pause(target: str | None, text: str) -> None:
    """Tell a session to finish its step, commit and wait, and record the
    pause (paused.py). No target lists the paused sessions."""
    if target is None:
        print(voice.paused_list(paused_mod.read()))
        return
    match, caller = _deliver(target, text or voice.PAUSE_MESSAGE)
    paused_mod.record(match.session_id, match.name, match.title, caller.name if caller else None, datetime.now())
    print(voice.paused_sent(match.title))


def cmd_resume(target: str, text: str) -> None:
    """Tell a paused session to continue, and remove its pause."""
    match, _caller = _deliver(target, text or voice.RESUME_MESSAGE)
    if paused_mod.forget(match.session_id):
        print(voice.resumed_sent(match.title))
    else:
        print(voice.not_paused(match.title))


# How long a session gets to exit after SIGTERM before close gives up.
CLOSE_WAIT_SECONDS = 15
# A session doing any of these has not finished.
UNFINISHED = (WORKING, WATCHING, STALLED)


def _pid_gone(pid: int, wait: float) -> bool:
    deadline = time.monotonic() + wait
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def _closable_free_shells(sessions: list[Session]) -> list[Session]:
    """The free terminals podbay may close, oldest launch first: plain
    shells a `podbay open` started whose claude has quit, that run nothing,
    and are not the podbay screen, Head Jeeves or this command's own."""
    free = {t["tty"] for t in inventory_mod.free_terminals(sessions)}
    if not free:
        return []
    with_claude = {s.tty for s in sessions if not s.is_shell and s.tty}
    skip = sources.busy_ttys() | _protected_ttys(sessions) | with_claude
    launched: dict[str, str] = {}
    for e in opened_mod.read():
        if e.get("tty"):
            launched[e["tty"]] = max(launched.get(e["tty"], ""), str(e.get("opened_at") or ""))
    shells = [s for s in sessions if s.is_shell and s.tty in free and s.tty not in skip]
    return sorted(shells, key=lambda s: launched.get(s.tty, ""))


def trim_free_terminals(sessions: list[Session], keep: int) -> int:
    """Close the oldest free terminals beyond `keep`. How many were closed."""
    extra = _closable_free_shells(sessions)
    extra = extra[: max(0, len(extra) - keep)]
    closed = 0
    for shell in extra:
        if iterm_mod.close_tty(shell.tty):
            closed += 1
    return closed


def _close_free_terminal(sessions: list[Session], target: str) -> bool:
    """`podbay close '#34'` on a free terminal: close its tab, and the
    window when it was the last tab. False when `target` names none."""
    number = target.strip().lstrip("#")
    match = next((s for s in _closable_free_shells(sessions) if s.terminal == number), None)
    if match is None:
        return False
    if not iterm_mod.close_tty(match.tty):
        print(f"terminal #{number} ({match.tty}) has no iTerm2 tab to close", file=sys.stderr)
        sys.exit(1)
    print(f"closed free terminal #{number}")
    return True


def cmd_close(target: str, force: bool) -> None:
    """End a finished Claude session (SIGTERM, as closing its terminal
    would) and close its iTerm2 tab, or its window when that tab was the
    window's only one. A session still working is left alone unless
    `force`; Head Jeeves' own session is never closed."""
    sessions = sources.gather_sessions(StateStore(), iterm_mod.ItermLister())
    match = find_session(sessions, target)
    if match is None:
        if _close_free_terminal(sessions, target):
            return
        print(f"no live session matches {target!r}", file=sys.stderr)
        sys.exit(1)
    if is_head_jeeves(match):
        print(voice.close_refused_head_jeeves(), file=sys.stderr)
        sys.exit(1)
    state = match.derive_status(datetime.now())
    if state in UNFINISHED and not force:
        print(voice.close_refused_working(match.title, STATUS_LABELS[state][1]), file=sys.stderr)
        sys.exit(1)
    tty = match.tty or iterm_mod.get_tty_for_pid(match.pid)
    if tty and tty in _protected_ttys(sessions):
        print(voice.close_refused_protected(match.title), file=sys.stderr)
        sys.exit(1)
    # Before the kill, so the TUI's next refresh already knows this end was
    # on purpose and sends Head Jeeves no "has ended" event.
    opened_mod.record_closed(match.session_id, datetime.now())
    try:
        os.kill(match.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    if not _pid_gone(match.pid, CLOSE_WAIT_SECONDS):
        print(voice.close_still_running(match.title, CLOSE_WAIT_SECONDS), file=sys.stderr)
        sys.exit(1)
    opened_mod.forget(match.session_id)
    if not tty or not iterm_mod.close_tty(tty):
        print(voice.closed_no_tab(match.title))
        return
    print(voice.closed(match.title, match.terminal))


def cmd_config(key: str | None, value: str | None) -> None:
    """`podbay config` lists every setting, `podbay config home-repo` prints
    one, `podbay config home-repo jeeves` sets it (takes effect at the next
    podbay start)."""
    if key is None:
        data = config.read()
        for name, field in sorted(config.KEYS.items()):
            print(f"{name} = {data.get(field, '')}")
        return
    if value is None:
        print(config.read().get(config.KEYS[key], ""))
        return
    if key == "user-name":
        value = voice.clean_name(value)
    if key == "head-jeeves-account" and value in REMOVED_LABELS:
        print(removed_message(value), file=sys.stderr)
        sys.exit(1)
    data = config.set_value(key, value)
    print(f"{key} = {data.get(config.KEYS[key], '')}  ({config.CONFIG_PATH}; restart podbay to apply)")


def cmd_notify(text: str, url: str | None = None) -> int:
    """`podbay notify <text>`: push one line to the user's phone through the
    configured notify command, with the board's URL as the link unless
    `url` says otherwise ("" for none). One line out; exit 1 when nothing was sent,
    never a traceback."""
    if macsteps.is_mac_step(text):
        print(voice.notify_mac_step(), file=sys.stderr)
        return 1
    sent, reason = notify_mod.send(text, url=url)
    if sent:
        print(voice.notify_sent())
        return 0
    print(voice.notify_off() if reason == "off" else voice.notify_failed(reason), file=sys.stderr)
    return 1


def cmd_inventory(as_table: bool, as_status: bool, exclude: list[str]) -> None:
    """Print the deterministic session inventory. Never touches the TUI.
    Default (no --table/--status) is JSON, one gather_sessions() call shared
    by every rendering, same as cmd_list."""
    state_store = StateStore()
    iterm_lister = iterm_mod.ItermLister()
    payload = build_payload(
        lambda: sources.gather_sessions(state_store, iterm_lister), set(exclude),
        empty_windows=iterm_lister.empty_windows,
        logged_out=lambda: logged_out_labels(discover()),
        login_ends=lambda: login_deadlines(discover()),
        screen_of=_session_screen_text,
        busy=sources.busy_ttys,
    )
    if payload.get("stale"):
        print(payload.get("stale_note", ""), file=sys.stderr)

    if as_table:
        print(render_table(payload))
    elif as_status:
        print(render_status(payload))
    else:
        json.dump(payload, sys.stdout, default=str)
        sys.stdout.write("\n")


def _can_fetch_usage(credential: dict | None) -> bool:
    """False for a logged-out account: `claude -p /usage` fails there after
    some seconds and writes Claude Code's files into a config dir that is
    waiting for its first /login. An unreadable login (None) still runs."""
    return credential is None or not credential_logged_out(credential)


def account_usage(account: Account) -> dict | None:
    """The account's `claude -p /usage` figures: the TUI's cache while it is
    fresh and from the current login, else one new run written back to it,
    else the stale cache."""
    path = usage.cache_path_for(account)
    credential = read_credential(account)
    stamp = login_stamp(credential)
    data = usage.read_cache(path, max_age=USAGE_REFRESH_SECONDS, login=stamp)
    if data is not None or not _can_fetch_usage(credential):
        return data or usage.read_cache(path)
    data = usage.fetch(account=account)
    if data is not None:
        data = {**data, "login": stamp}
        usage.write_cache(data, path)
        return data
    return usage.read_cache(path)


def _quota_entries(accounts: list[Account], fetch: bool = True) -> list[dict]:
    """quota.account_entry for every account. fetch=False reads the /usage
    cache at any age and never runs claude, so the TUI can call it on a
    keypress."""
    snapshots = sources.read_status_snapshots()
    now = time.time()
    return [
        quota.account_entry(
            a, sources.newest_limits(snapshots, a.label),
            account_usage(a) if fetch else usage.read_cache(usage.cache_path_for(a)), now,
            quota.SEEN_PATH, logged_in(a), login_deadline(read_credential(a)),
        )
        for a in accounts
    ]


def _limit_quota_entries(accounts: list[Account], since: dict[str, datetime]) -> dict[str, dict]:
    """Quota entries by account for autoresume. An account in `since` gets a
    new /usage run when its cache is older than that time: a reading from
    before the reset cannot tell that the window reset."""
    for account in accounts:
        when = since.get(account.label)
        if when is None:
            continue
        path = usage.cache_path_for(account)
        cached = usage.read_cache(path)
        credential = read_credential(account)
        if not _can_fetch_usage(credential):
            continue
        if cached is None or cached.get("fetched_at", 0) < when.timestamp():
            data = usage.fetch(account=account)
            if data is not None:
                usage.write_cache({**data, "login": login_stamp(read_credential(account))}, path)
    return {e["account"]: e for e in _quota_entries(accounts, fetch=False)}


def _still_on_limit(accounts: list[Account], session: Session, key: str) -> bool:
    """A last read of the transcript: the scan behind `session` can be many
    seconds old on a loaded machine."""
    account = next((a for a in accounts if a.label == session.account), None)
    path = sources.transcript_path_for(session.cwd, session.session_id, account.projects_dir) if account else None
    stop = sources.read_limit_stop(path, session.session_id) if path else None
    return stop is not None and autoresume.stop_key(session.session_id, stop) == key


def _session_screen(session: Session) -> str | None:
    tty = iterm_mod.find_tty(session.pid)
    return iterm_mod.read_session_text(tty, max_lines=25) if tty else None


def _session_screen_text(session: Session) -> str | None:
    tty = iterm_mod.find_tty(session.pid)
    return iterm_mod.read_session_text(tty, max_lines=30) if tty else None


def _send_limit_resume(session: Session, text: str) -> str:
    tty = iterm_mod.find_tty(session.pid)
    if not tty:
        return "missing"
    outcome = iterm_mod.send_text_retrying(tty, text)
    if outcome == "sent":
        opened_mod.record_sent(session.session_id, text, "podbay", datetime.now())
    return outcome


def cmd_accounts(as_json: bool) -> None:
    """Every account's windows and a suggested account and model for a new
    session (see quota.py)."""
    data = quota.payload(_quota_entries(discover()), config.never_suggest_models())
    if as_json:
        json.dump(data, sys.stdout)
        sys.stdout.write("\n")
    else:
        print(quota.render(data))


def main() -> None:
    parser = argparse.ArgumentParser(prog="podbay")
    parser.add_argument(
        "--no-splash", action="store_true", help="skip the startup splash animation"
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("list", help="print sessions as plain text")

    target_help = "session name, pid, id, terminal number (#6), repo, or a fragment of its title"

    focus_parser = sub.add_parser("focus", help="focus a session's iTerm2 tab")
    focus_parser.add_argument("target", help=target_help)

    send_parser = sub.add_parser("send", help="send a message to a session's iTerm2 tab")
    send_parser.add_argument("target", help=target_help)
    send_parser.add_argument("text", nargs="+", help="message text")

    screen_parser = sub.add_parser("screen", help="print the visible text of a session's iTerm2 tab (an open permission dialog shows here, not in the transcript)")
    screen_parser.add_argument("target", help=target_help)
    screen_parser.add_argument("--lines", type=int, default=40, help="how many of the last lines (default 40)")

    key_parser = sub.add_parser("key", help="press keys in a session's tab, to answer a selection dialog `send` cannot: enter, esc, up, down, left, right, tab, space, or a digit")
    key_parser.add_argument("target", help=target_help)
    key_parser.add_argument("keys", nargs="+", help="keys in order, e.g. down enter, or 2")

    pause_parser = sub.add_parser("pause", help="tell a session to finish its current step, commit and wait, and record the pause; no target lists the paused sessions")
    pause_parser.add_argument("target", nargs="?", help=target_help)
    pause_parser.add_argument("text", nargs="*", help="the message (default: finish the step, commit, wait for a resume message)")

    resume_parser = sub.add_parser("resume", help="tell a paused session to continue, and remove its pause")
    resume_parser.add_argument("target", help=target_help)
    resume_parser.add_argument("text", nargs="*", help="the message (default: continue from the step where you stopped)")

    notify_parser = sub.add_parser("notify", help="push one line to the user's phone through `podbay config notify-command` (see podbay/notify.py)")
    notify_parser.add_argument("text", nargs="+", help="the message, one standalone sentence")
    notify_parser.add_argument("--url", default=None, metavar="URL", help="where tapping the notification lands (default: the phone app's board, config mobile-url)")
    notify_parser.add_argument("--no-url", action="store_true", help="no link at all")
    notify_parser.add_argument("--line", default=None, metavar="ID", help="open this line's reply sheet in the phone app (a session id; needs mobile-url)")

    config_parser = sub.add_parser("config", help="show or set a podbay setting (see podbay/config.py)")
    config_parser.add_argument("key", nargs="?", choices=sorted(config.KEYS), help="the setting; none lists them all")
    config_parser.add_argument("value", nargs="?", help="the new value; none prints the current one; '' clears it")

    reply_parser = sub.add_parser("reply", help="answer a message from the phone app; the app shows it under the message")
    reply_parser.add_argument("id", help="the message id from the /head-jeeves phone event")
    reply_parser.add_argument("text", nargs="+", help="one or two plain lines, at most 300 characters, no markdown")
    reply_parser.add_argument("--checked", action="store_true",
                              help="send a reply with probably, likely or my guess in it: the words are meant")
    say_parser = sub.add_parser("say", help="Head Jeeves writes one line to the phone app's thread himself, not as an answer")
    say_parser.add_argument("text", nargs="+", help="one line")
    mobile_parser = sub.add_parser("mobile", help="the phone app: passkey-allow opens a 15 minute passkey window, signout ends every sign-in, audit prints 7 days")
    mobile_parser.add_argument("action", choices=["passkey-allow", "signout", "audit"])
    snapshot_parser = sub.add_parser("snapshot", help="write the phone app's state as JSON (podbay/snapshot.py)")
    snapshot_parser.add_argument("--out", default=None, metavar="PATH", help=f"where to write it (default {SNAPSHOT_PATH})")
    excerpt_parser = sub.add_parser("excerpt", help="print a session's last turns as plain text (what Head Jeeves reads)")
    excerpt_parser.add_argument("target", help=target_help)
    excerpt_parser.add_argument("--turns", type=int, default=reviewer.TURNS, help=f"how many entries (default {reviewer.TURNS})")
    excerpt_parser.add_argument("--last", action="store_true", help="only the newest AGENT message, whole")
    excerpt_parser.add_argument("--since-compact", action="store_true", help="every entry since the session's last compact (--turns ignored)")

    open_parser = sub.add_parser("open", help="start a claude session in a free terminal (or a new window) and wait until it is up")
    open_parser.add_argument("directory", help="the repo it is for; it starts in the home base and is told this in its first prompt")
    open_parser.add_argument("--account", default=None, metavar="LABEL", help="the account to run as (default: the default account)")
    open_parser.add_argument("--model", default=None, metavar="ID", help="the model, passed to claude as --model: an alias (fable, opus, sonnet, haiku) or a full id (default: the account's default)")
    open_parser.add_argument("--name", default=None, metavar="NAME", help="the session name (claude -n)")
    open_parser.add_argument("--wait", type=int, default=OPEN_WAIT_SECONDS, metavar="SECONDS", help="how long to wait for claude to come up (0: do not wait)")
    open_parser.add_argument("prompt", nargs="*", help="the first prompt, handed to claude through a file")

    close_parser = sub.add_parser("close", help="end a finished claude session and close its iTerm2 tab, or its window when that was the only tab")
    close_parser.add_argument("target", help=target_help)
    close_parser.add_argument("--force", action="store_true", help="close it even while it is working")

    accounts_parser = sub.add_parser("accounts", help="each account's 5-hour, 7-day and per-model windows, and the account and model to open a new session on")
    accounts_parser.add_argument("--json", action="store_true", help="print JSON (default: a short summary)")

    inventory_parser = sub.add_parser("inventory", help="print a deterministic session inventory")
    inventory_parser.add_argument("--json", action="store_true", help="print JSON (default)")
    inventory_parser.add_argument("--table", action="store_true", help="print as a plain-text table")
    inventory_parser.add_argument("--status", action="store_true", help="print as a status digest")
    inventory_parser.add_argument(
        "--exclude", action="append", default=[], metavar="NAME",
        help="session name or short id to exclude (repeatable)",
    )

    args = parser.parse_args()
    logs.configure()
    logs.install_excepthook()
    log.info("start pid=%d argv=%s", os.getpid(), sys.argv[1:])

    if args.command == "config":
        cmd_config(args.key, args.value)
    elif args.command == "list":
        cmd_list()
    elif args.command == "focus":
        cmd_focus(args.target)
    elif args.command == "send":
        cmd_send(args.target, " ".join(args.text))
    elif args.command == "pause":
        cmd_pause(args.target, " ".join(args.text))
    elif args.command == "resume":
        cmd_resume(args.target, " ".join(args.text))
    elif args.command == "notify":
        url = "" if args.no_url else args.url
        if args.line and url is None:
            url = notify_mod.line_url(args.line)
        sys.exit(cmd_notify(" ".join(args.text), url))
    elif args.command == "snapshot":
        cmd_snapshot(Path(args.out) if args.out else None)
    elif args.command == "reply":
        sys.exit(cmd_reply(args.id, " ".join(args.text), args.checked))
    elif args.command == "say":
        sys.exit(cmd_say(" ".join(args.text)))
    elif args.command == "mobile":
        sys.exit(cmd_mobile(args.action))
    elif args.command == "screen":
        cmd_screen(args.target, args.lines)
    elif args.command == "key":
        cmd_key(args.target, args.keys)
    elif args.command == "excerpt":
        cmd_excerpt(args.target, args.turns, args.last, args.since_compact)
    elif args.command == "open":
        cmd_open(args.directory, args.account, args.name, " ".join(args.prompt), args.wait, args.model)
    elif args.command == "close":
        cmd_close(args.target, args.force)
    elif args.command == "accounts":
        cmd_accounts(args.json)
    elif args.command == "inventory":
        cmd_inventory(args.table, args.status, args.exclude)
    else:
        no_splash = args.no_splash or os.environ.get("PODBAY_NO_SPLASH") == "1"
        # Captured before Textual takes the alternate screen, so the splash
        # can draw the eye over what the terminal was showing.
        backdrop = None if no_splash else iterm_mod.capture_own_screen()
        app = PodbayApp(
            no_splash=no_splash,
            backdrop=backdrop,
            notifications_path=notifications.LOG_PATH,
            voice_mode=config.voice_mode(),
            head_jeeves=config.head_jeeves_on(),
            head_jeeves_model=config.head_jeeves_model(),
            head_jeeves_account=config.head_jeeves_account(),
            head_jeeves_compact_at=config.head_jeeves_compact_at(),
            ask_name=not os.environ.get("PODBAY_USER") and not config.user_name(),
        )
        run_screen(app)


def run_screen(app: "PodbayApp") -> None:
    """Run the screen so the terminal is restored and an exit line is
    logged on every way out: a normal quit, a crash, SIGTERM, SIGHUP and
    SIGQUIT. (SIGKILL cannot be caught; bin/podbay restores the terminal
    after it, and the next start does too.)"""

    def leave(reason: str, code: int) -> None:
        logs.restore_terminal()
        log.info("exit %s", reason)
        logging.shutdown()
        os._exit(code)

    def on_signal(signum, _frame):
        leave(f"signal={signal.Signals(signum).name}", 128 + signum)

    for name in ("SIGTERM", "SIGHUP", "SIGQUIT"):
        signal.signal(getattr(signal, name), on_signal)
    logs.restore_terminal()  # a killed predecessor may have left mouse mode on
    selfupdate.record_screen()
    try:
        app.run()
    except BaseException as error:
        log.critical("the screen crashed", exc_info=True)
        leave(f"crash={type(error).__name__}: {error}", 1)
    logs.restore_terminal()
    log.info("exit return_code=%s%s", app.return_code, " (forced)" if app._force_quit else "")
    if app._restart:
        logging.shutdown()
        selfupdate.restart(sys.argv[1:])
    if app._force_quit:
        logging.shutdown()
        os._exit(app.return_code or 0)


if __name__ == "__main__":
    main()
