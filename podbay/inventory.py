"""Podbay's own deterministic session inventory: the JSON payload, table and
status views another agent reads instead of the TUI. Built entirely from
Session objects gather_sessions() already produces -- no direct file reads
here."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import machine, opened as opened_mod, paused as paused_mod, selfupdate, voice
from .accounts import REMOVED_LABELS
from .iterm import dialog_on_screen
from .model import HOME_BASE, Session, is_head_jeeves, repo_groups
from .sources import REPOS_DIR

_WS_RE = re.compile(r"\s+")


def _collapse(text: str, limit: int) -> str:
    return _WS_RE.sub(" ", text).strip()[:limit]


def repo_for_cwd(cwd: str) -> str:
    if not cwd:
        return ""
    p = Path(cwd)
    try:
        rel = p.relative_to(REPOS_DIR)
        return rel.parts[0] if rel.parts else p.name
    except ValueError:
        return p.name


def home_repo(s: Session) -> str:
    """The repo of the session: the directory `podbay open` was given when
    it started it, else the folder it started in."""
    return repo_for_cwd(s.opened_dir or s.cwd)


def work_repo(s: Session) -> str:
    for repos in (s.repos_edited, s.repos_touched):
        others = sorted(r for r in repos if r != HOME_BASE)
        if others:
            return others[0]
    return home_repo(s)


def _session_dict(s: Session, now: datetime, paused: dict[str, dict] | None = None, logged_out: set[str] | None = None) -> dict:
    # One clock for state and age: activity_at counts the subagents too.
    idle_minutes = round(s.age_seconds(now) / 60, 1) if s.has_transcript else None
    return {
        "name": s.name,
        "state": s.derive_status(now),
        "age_seconds": s.age_seconds(now),
        "parked_until": s.parked_until.isoformat() if s.parked_until else None,
        # Head Jeeves paused it under overload (`podbay pause`): {"paused_at",
        # "by"} until `podbay resume`, else None.
        "paused": {k: (paused or {})[s.session_id].get(k) for k in ("paused_at", "by")} if s.session_id in (paused or {}) else None,
        # What the session is about: the tab title Claude Code sets from the
        # first prompt. The handle to use when talking about it.
        "title": s.title,
        "head_jeeves": is_head_jeeves(s),
        # Who started it with `podbay open`: "head-jeeves" marks the ones
        # Head Jeeves closes when they are done.
        "opened_by": s.opened_by,
        "account": s.account,
        # The account label was removed (accounts.REMOVED_LABELS) while this
        # claude still runs on it: listed all the same, marked as removed.
        "account_removed": s.account in REMOVED_LABELS,
        # Its account's login has expired or was logged out, or the session
        # has answered "Login expired · Please run /login" itself: it is
        # dead until someone runs /login in it (accounts.logged_in).
        "login_expired": s.account in (logged_out or set()) or s.login_expired_at is not None,
        # The usage limit it sits on; podbay resumes it after the reset
        # (autoresume.py).
        "limit_stop": {**s.limit_stop, "at": s.limit_stop["at"].isoformat()} if s.limit_stop else None,
        "remote_url": s.remote_url,
        "tab": s.terminal,
        "short_id": s.session_id[:6],
        "session_id": s.session_id,
        "pid": s.pid,
        "cwd": s.cwd,
        "repo": home_repo(s),
        # The repo the session works in: edited first, else touched, the home
        # base only when nothing else. What the board shows.
        "work_repo": work_repo(s),
        "repos_touched": sorted(s.repos_touched),
        "repos_edited": sorted(s.repos_edited),
        "git_branch": s.git_branch,
        "registry_status": s.status,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "last_activity_at": s.activity_at.isoformat() if s.has_transcript else None,
        "idle_minutes": idle_minutes,
        "turn_ended": s.turn_ended,
        # Background Bash commands and Monitors still running: while there
        # is one the session is not idle, whatever its last turn says.
        "background_tasks": len(s.running_background_tasks(now)),
        "last_text": _collapse(s.recap, 300) if s.recap else None,
        "waiting_on": s.waiting_on,
        "context_pct": s.context_pct,
        # What it runs on now, from the status line; and what `podbay open
        # --model` asked for at launch (None: the account's default).
        "model": s.model,
        "opened_model": s.opened_model,
        "has_transcript": s.has_transcript,
    }


def unlisted_terminals(sessions: list[Session], empty_windows: list) -> list[dict]:
    """The terminals a view of the sessions would not show: windows iTerm2
    lists with no tab (`empty_windows`, WindowInfo). Each is a blank window
    nothing owns, so each is named here as a problem."""
    return [{"terminal": str(w.number) if w.number else None, "kind": "empty window", "tty": None} for w in empty_windows]


def free_terminals(sessions: list[Session], busy: set[str] | None = None) -> list[dict]:
    """Plain shells a `podbay open` started, whose claude has quit. They are
    free: the next `podbay open` types into one, so they are not a problem.
    A tty in `busy` (sources.busy_ttys: a program other than the shell in
    the foreground) is never free, whatever runs there: a claude on a
    config dir podbay reads no registry from counts as busy too."""
    started = {e.get("tty") for e in opened_mod.read() if e.get("tty")}
    return [{"terminal": s.terminal, "tty": s.tty} for s in sessions if s.is_shell and s.tty in started and s.tty not in (busy or set())]


def inventory_payload(
    sessions: list[Session], exclude: set[str], empty_windows: list | None = None, logged_out: set[str] | None = None,
    login_ends: dict[str, float] | None = None,
    screen_of: Callable[[Session], str | None] | None = None,
    busy: set[str] | None = None,
) -> dict:
    """The deterministic inventory: registry+transcript join already done by
    gather_sessions(), filtered to real Claude sessions (shell panes carry no
    registry entry and are excluded), minus anything in `exclude` (matched by
    session id, short id, or name), sorted by repo then name."""
    now = datetime.now()
    kept = [
        s for s in sessions
        if not s.is_shell
        and s.session_id not in exclude
        and s.session_id[:6] not in exclude
        and s.name not in exclude
    ]
    kept.sort(key=lambda s: (repo_for_cwd(s.cwd), s.name))

    paused = paused_mod.by_id()
    session_dicts = [_session_dict(s, now, paused, logged_out) for s in kept]
    if screen_of is not None:
        # Only a session that looks stuck is read: one osascript per tab.
        for s, d in zip(kept, session_dicts):
            d["dialog"] = None
            if d["waiting_on"] is not None or d["state"] in ("needs_you", "blocked"):
                d["dialog"] = dialog_on_screen(screen_of(s))
    groups = repo_groups(kept)
    waiting = [s["name"] for s in session_dicts if s["waiting_on"] is not None or s.get("dialog")]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "self": None,
        "sessions": session_dicts,
        "repo_groups": groups,
        "waiting": waiting,
        # The accounts whose login has expired: no session runs on them.
        "logged_out_accounts": sorted(logged_out or ()),
        "login_expired": [s["name"] for s in session_dicts if s["login_expired"]],
        # When each logged-in account's login ends (accounts.login_deadline):
        # after it, its sessions answer "Login expired" until /login.
        "login_ends": {a: datetime.fromtimestamp(t, timezone.utc).isoformat() for a, t in sorted((login_ends or {}).items())},
        "unlisted_terminals": unlisted_terminals(sessions, empty_windows or []),
        "free_terminals": free_terminals(sessions, busy),
    }


# The last scan that finished, kept so an inventory asked for while the
# machine is starved answers at once from it, marked stale, instead of
# waiting minutes on iTerm2 (2026-10-06: 120 s and no answer).
SNAPSHOT_PATH = machine.STATE_DIR / "inventory.json"
BUDGET_SECONDS = 20.0
MACHINE_BUDGET_SECONDS = 6.0


def save_snapshot(payload: dict, path: Path | None = None) -> None:
    path = path or SNAPSHOT_PATH
    tmp = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, default=str))
        os.replace(tmp, path)
    except OSError:
        pass


def load_snapshot(path: Path | None = None) -> dict | None:
    try:
        data = json.loads((path or SNAPSHOT_PATH).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("sessions"), list) else None


def apply_exclude(payload: dict, exclude: set[str]) -> dict:
    """`payload` without the sessions in `exclude` (matched like
    inventory_payload does), its waiting list and repo groups cut to match."""
    if not exclude:
        return dict(payload)
    sessions = [
        s for s in payload["sessions"]
        if s.get("session_id") not in exclude and s.get("short_id") not in exclude and s.get("name") not in exclude
    ]
    names = {s["name"] for s in sessions}
    groups = [{**g, "sessions": [n for n in g["sessions"] if n in names]} for g in payload.get("repo_groups", [])]
    return {
        **payload,
        "sessions": sessions,
        "repo_groups": [g for g in groups if len(g["sessions"]) >= 2],
        "waiting": [n for n in payload.get("waiting", []) if n in names],
        "login_expired": [n for n in payload.get("login_expired", []) if n in names],
    }


def _within(fn: Callable, budget: float):
    """(finished, value, error): `fn` run on a daemon thread that is left
    behind when it does not finish within `budget` seconds."""
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001 -- any failure is an answer too
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(budget)
    return "value" in box, box.get("value"), box.get("error")


def build_payload(
    gather: Callable[[], list[Session]], exclude: set[str],
    budget: float = BUDGET_SECONDS, path: Path | None = None,
    machine_budget: float = MACHINE_BUDGET_SECONDS,
    empty_windows: Callable[[], list] | None = None,
    logged_out: Callable[[], set[str]] | None = None,
    login_ends: Callable[[], dict[str, float]] | None = None,
    screen_of: Callable[[Session], str | None] | None = None,
    busy: Callable[[], set[str]] | None = None,
) -> dict:
    """The inventory, live when the scan finishes within `budget` seconds
    (and then saved as the snapshot), otherwise the last saved one with
    "stale": true, how old it is and why. The machine's health is in it
    either way, under "machine", and so is how far the installed code is
    behind origin/main, under "release" (None when it is current), and the
    running screen's pid and commit, under "screen" (selfupdate.screen_status)."""
    sample_done, sample, _ = _within(machine.snapshot, machine_budget)
    health = sample if sample_done and sample else {}
    done, sessions, error = _within(gather, budget)
    if done:
        full = inventory_payload(sessions, set(), empty_windows() if empty_windows else None, logged_out() if logged_out else None,
                                 login_ends() if login_ends else None, screen_of, busy() if busy else None)
        save_snapshot(full, path)
        payload = apply_exclude(full, exclude)
        payload["stale"] = False
    else:
        reason = machine.overload_reason(health) or (f"scan failed: {error}" if error else None)
        snapshot = load_snapshot(path)
        if snapshot is not None:
            payload = apply_exclude(snapshot, exclude)
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(snapshot["generated_at"])).total_seconds()
            except (KeyError, ValueError, TypeError):
                age = None
            payload["stale_age_seconds"] = round(age) if age is not None else None
            payload["stale_note"] = voice.inventory_stale(age if age is not None else 0, reason)
        else:
            payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(), "self": None,
                "sessions": [], "repo_groups": [], "waiting": [], "stale_age_seconds": None,
                "stale_note": voice.inventory_unavailable(reason),
            }
        payload["stale"] = True
        payload["stale_reason"] = reason
    payload["machine"] = health
    payload["release"] = selfupdate.release_lag()
    payload["screen"] = selfupdate.screen_status()
    return payload


def login_end_epochs(payload: dict) -> dict[str, float]:
    """The payload's login_ends as epoch seconds; an entry that does not
    parse is left out."""
    found = {}
    for account, at in (payload.get("login_ends") or {}).items():
        try:
            found[account] = datetime.fromisoformat(at).timestamp()
        except (TypeError, ValueError):
            continue
    return found


def machine_lines(payload: dict) -> list[str]:
    """The machine as plain lines, and the stale note first when there is
    one: what the table and status views print under or above the sessions."""
    lines = [payload["stale_note"]] if payload.get("stale") and payload.get("stale_note") else []
    if payload.get("logged_out_accounts"):
        lines.append(voice.logged_out_line(payload["logged_out_accounts"], payload.get("login_expired", [])))
    if payload.get("login_ends"):
        lines.append(voice.login_ends_line(login_end_epochs(payload), time.time()))
    if payload.get("release"):
        lines.append(voice.release_line(payload["release"]))
    if payload.get("screen") and not (payload["screen"]["running"] and payload["screen"]["current"]):
        lines.append(voice.screen_line(payload["screen"]))
    if payload.get("unlisted_terminals"):
        lines.append(voice.unlisted_line(payload["unlisted_terminals"]))
    if payload.get("free_terminals"):
        lines.append(voice.free_line(payload["free_terminals"]))
    health = payload.get("machine") or {}
    if health:
        lines.append("machine: " + voice.machine_line(health))
        for label, key in (("cpu", "cpu"), ("memory", "mem")):
            line = voice.top_line(label, (health.get("top") or {}).get(key, []), key)
            if line:
                lines.append(line)
    return lines


def render_table(payload: dict) -> str:
    sessions = payload["sessions"]
    groups = payload["repo_groups"]
    # STATUS is the derived state (working, watching, needs_you ...), never the
    # raw registry status: the registry says "shell" for a Claude session
    # whose tool is a shell, which read as "claude is gone" (2026-11-24).
    headers = ["TAB", "TITLE", "NAME", "ACCT", "REPOS", "STATUS", "IDLE", "CTX%", "WAITING", "LAST"]
    rows = []
    for s in sessions:
        repos = [r + ("*" if r in s["repos_edited"] else "") for r in s["repos_touched"]]
        rows.append([
            f"#{s['tab']}" if s.get("tab") else "-",
            (s.get("title") or "-")[:40], s["name"] or s["short_id"], (s.get("account") or "-") + (" (removed)" if s.get("account_removed") else ""), ",".join(repos) or "-", (s.get("state") or s["registry_status"]) + (" paused" if s.get("paused") else "") + (" login-expired" if s.get("login_expired") else ""),
            f"{s['idle_minutes']}m" if s["idle_minutes"] is not None else "-",
            f"{s['context_pct']:.0f}" if isinstance(s["context_pct"], (int, float)) else "-",
            (s["waiting_on"]["kind"] if s["waiting_on"] else "-") + (" dialog" if s.get("dialog") else ""),
            (s["last_text"] or "-")[:60],
        ])
    widths = [max(len(h), *(len(str(r[i])) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))]
    lines += ["  ".join(str(c).ljust(widths[i]) for i, c in enumerate(row)) for row in rows]
    lines += [f"same repo: {g['repo']} -> {', '.join(g['sessions'])}" for g in groups]
    lines += machine_lines(payload)
    return "\n".join(lines)


def _local_hhmm(iso_ts: str | None) -> str:
    if not iso_ts:
        return "?"
    try:
        return datetime.fromisoformat(iso_ts).strftime("%H:%M")
    except ValueError:
        return "?"


def _repos_label(s: dict) -> list[str]:
    """The repos a session works in, the home base left out unless it is the
    only one."""
    repos = sorted(set(s["repos_touched"]) - {HOME_BASE})
    return repos or ([HOME_BASE] if HOME_BASE else ["-"])


def render_status(payload: dict) -> str:
    sessions = payload["sessions"]
    groups = payload["repo_groups"]
    lines: list[str] = []

    for s in sessions:
        if not s["waiting_on"]:
            continue
        repos = _repos_label(s)
        idle = s["idle_minutes"]
        idle_str = f"{idle:g}" if idle is not None else "?"
        detail = (s["waiting_on"].get("detail") or "")[:120]
        lines.append(
            f"{s['name']} · {','.join(repos)} · waiting on: {s['waiting_on']['kind']} {detail}"
            f" · since {_local_hhmm(s['last_activity_at'])} ({idle_str} min)"
        )

    for s in sessions:
        if s.get("dialog"):
            lines.append(f"{s['name']} · dialog open: {voice.dialog_options_text(s['dialog'])} · answer with podbay key")

    for s in sessions:
        if s["waiting_on"] or not s["turn_ended"]:
            continue
        repos = _repos_label(s)
        last = (s["last_text"] or "")[:100]
        lines.append(f"{s['name']} · {','.join(repos)} · done: {last}")

    busy_names = [s["name"] for s in sessions if not s["waiting_on"] and s["turn_ended"] is not True]
    if busy_names:
        lines.append(f"busy: {', '.join(busy_names)}")
    paused_names = [s["name"] for s in sessions if s.get("paused")]
    if paused_names:
        lines.append(f"paused: {', '.join(paused_names)}")
    if payload.get("logged_out_accounts"):
        lines.append(voice.logged_out_line(payload["logged_out_accounts"], payload.get("login_expired", [])))
    if payload.get("login_ends"):
        lines.append(voice.login_ends_line(login_end_epochs(payload), time.time()))

    for g in groups:
        lines.append(f"same repo: {g['repo']} ({', '.join(g['sessions'])})")

    if payload.get("stale") and payload.get("stale_note"):
        lines.append(payload["stale_note"])
    elif (payload.get("machine") or {}).get("overloaded"):
        lines.append(f"machine is overloaded ({payload['machine']['overloaded']})")

    return "\n".join(lines)
