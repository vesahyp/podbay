"""The board's lines: what needs the user, grouped by section, from the
inventory and Head Jeeves' headlines. `podbay snapshot` puts them in
state.json, and both views read that one file: the phone app and the
board screen in the TUI (boardview.py, key b). So the Mac and the phone
always show the same lines (docs/adr/0002-one-phone-app.md).

The lines read like a status page for the person who owns the work,
grouped by project, never by session, and every line stands alone: no line
refers to an earlier message, and a link is the full URL.

- decision: only the real questions a session asks.
- shipped: one line per project that shipped today, its full URL, and the
  steps to check it.
- finished: sessions done today that Head Jeeves has not written a line for.
- progress: one line per project, with roughly when.

A line Head Jeeves wrote goes stale when its session stops: a progress
line whose session is idle over STALE_IDLE, stopped on a usage limit or
ended, and a decision line keyed by a session id whose session is
limit-stopped or ended. A decision's session waits idle by design, so idle
alone does not make it stale. A stale line is marked on the board (its
`when` says why) and listed in `stale_lines`, which the screen turns into
one event for Head Jeeves per line (stale_to_tell).

The lines need judgment, so Head Jeeves supplies them in
~/.local/state/podbay/headlines.json, keyed by session id (see
HEADLINES_PATH and the head-jeeves skill for the format). A session with no
headline falls back to the first sentence of its recap, cleaned of
markdown and never cut mid-word.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .model import DUE, HOME_BASE, NEEDS_YOU, PARKED, STALLED, WATCHING, WORKING, asks_user, humanize_age

STATE_DIR = Path.home() / ".local" / "state" / "podbay"
# {"<session id>": {"kind": "decision|shipped|progress", "text": "...",
#   "link": "https://...", "steps": ["...", "..."], "repo": "sora",
#   "at": "2026-10-03T19:40", "options": ["...", "..."]}}; only kind and
# text are required. Any other kind keeps that session off the board. A
# shipped entry whose session has ended stays on the board under `repo`
# until the user marks it tested (`tested` is set to a time, by
# mark_tested) or SHIPPED_DAYS after `at`.
HEADLINES_PATH = STATE_DIR / "headlines.json"
LINE_CHARS = 160
SHIPPED_DAYS = 7
TESTED_TEXT = "Tested"  # the phone message that means: mark the line tested
KINDS = ("decision", "shipped", "progress")
# A progress line over a session idle this long is stale: a line said
# "today" over a session that had stopped hours before (2026-11-21).
STALE_IDLE = timedelta(minutes=30)
# What the screen already told Head Jeeves: {line key: why}.
STALE_TOLD_PATH = STATE_DIR / "stale-told.json"
# A decision or shipped line says what changed: `was` (before) and `now`
# (after), one short sentence each, shown under the line. An entry of
# these kinds without both stays off the board, and Head Jeeves hears of
# it once (collect's `held`), so a vague line never reaches the user.
WAS_NOW_KINDS = ("decision", "shipped")
# What the screen already told Head Jeeves about: [line key, ...].
INCOMPLETE_TOLD_PATH = STATE_DIR / "incomplete-told.json"
# The sections in order: Head Jeeves' kinds, plus the finished sessions he
# has not written a line for yet.
_BUCKETS = (*KINDS, "finished")

# A session waiting on one of these has asked the user something.
_ASK_KINDS = {
    "ask_user_question": "asks you a question",
    "question_text": "asks you a question",
    "prompt": "has a dialog open",
    "permission": "wants permission",
}
# The sessions that work on podbay itself (Head Jeeves names his fault
# sessions podbay-fix-<what>): plumbing, not the user's work.
_FIX_PREFIX = "podbay-"


# --- the words ---------------------------------------------------------------

_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_EMPH_RE = re.compile(r"\*\*|__|\*|`")
_HEAD_RE = re.compile(r"(^|\s)#{1,6}\s+")
_BULLET_RE = re.compile(r"(?:^|\s)[-•]\s+(?=\S)")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+(?=[\"'“(\[A-ZÅÄÖ0-9])")
_URL_RE = re.compile(r"https?://[^\s)>\]]+")


def clean_line(text: str | None, limit: int = LINE_CHARS) -> str:
    """The first sentence of an agent's text as one plain line: markdown
    gone, a list cut where it starts, and when it is still too long, cut
    at a word boundary with an ellipsis, never inside a word."""
    text = _LINK_RE.sub(r"\1", text or "")
    text = _EMPH_RE.sub("", text)
    text = _HEAD_RE.sub(r"\1", text)
    text = " ".join(text.split())
    text = _BULLET_RE.split(text)
    text = next((part.strip() for part in text if part.strip()), "")  # a list is never part of the first line
    text = _SENTENCE_END_RE.split(text, maxsplit=1)[0].strip().rstrip(":;,").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit + 1]
    space = cut.rfind(" ")
    cut = cut[:space] if space > limit // 2 else text[:limit]
    return cut.rstrip(" ,;:.-") + "…"


def full_text(text: str | None, limit: int = 2000) -> str:
    """The whole of an agent's text as plain words: markdown gone, spaces
    collapsed, nothing cut but a runaway text. The phone shows it when the
    user taps a line that clean_line shortened."""
    text = _LINK_RE.sub(r"\1", text or "")
    text = _EMPH_RE.sub("", text)
    text = _HEAD_RE.sub(r"\1", text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def load_headlines(path: Path | None = None) -> tuple[dict[str, dict], str | None]:
    """Head Jeeves' lines, and the reason when the file cannot be used. A
    missing file is the normal case: no lines, no error."""
    path = path or HEADLINES_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as exc:
        return {}, f"{path}: {exc}"
    if not isinstance(data, dict):
        return {}, f"{path}: expected an object keyed by session id"
    return {str(k): v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("text"), str)}, None


def lacks_was_now(headline: dict) -> bool:
    """A decision or shipped entry without a non-empty `was` and `now`."""
    if headline.get("kind") not in WAS_NOW_KINDS:
        return False
    return not all(isinstance(headline.get(f), str) and headline[f].strip() for f in ("was", "now"))


def _held(key: str, kind: str, headline: dict) -> dict:
    """One line the board left off for want of `was` or `now`."""
    return {"key": key, "kind": kind, "text": clean_line(headline.get("text"), 2 * LINE_CHARS)}


def load_incomplete_told(path: Path | None = None) -> set[str]:
    try:
        data = json.loads((path or INCOMPLETE_TOLD_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(k) for k in data} if isinstance(data, list) else set()


def save_incomplete_told(told: set[str], path: Path | None = None) -> None:
    path = path or INCOMPLETE_TOLD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(told)) + "\n", encoding="utf-8")
    tmp.replace(path)


def _was_now(headline: dict | None) -> dict:
    return {f: clean_line(str((headline or {}).get(f) or ""), LINE_CHARS) or None for f in ("was", "now")}


def _headline(session: dict, headlines: dict[str, dict]) -> dict | None:
    for key in (session.get("session_id"), session.get("short_id")):
        if key and key in headlines:
            return headlines[key]
    return None


def _project(session: dict, headline: dict | None) -> str:
    """The project a session's line belongs to: its repo, or, for work done
    from the home base with no other repo, what the session is about."""
    if headline and headline.get("repo"):
        return str(headline["repo"])
    repo = session.get("work_repo") or session.get("repo") or ""
    if repo and repo != HOME_BASE:
        return repo
    return session.get("title") or repo or session.get("name") or "?"


def _target(session: dict) -> str:
    """How a reply addresses a session to Head Jeeves: the terminal number
    when known, else the session's name; then its repo. Never `#?`."""
    repo = session.get("work_repo") or session.get("repo") or ""
    if session.get("tab"):
        return f"#{session['tab']} {repo}".strip()
    name = session.get("name") or ""
    return name if not repo or repo == name else f"{name} {repo}".strip()


def _ended_target(repo: str) -> str:
    """How a reply addresses a shipped line whose session has ended: the
    repo, and that the session is gone, so Head Jeeves opens a new one."""
    return f"{repo} (session ended)"


def _ask(session: dict) -> str | None:
    waiting = session.get("waiting_on") or {}
    kind = waiting.get("kind")
    if kind not in _ASK_KINDS:
        return None
    return clean_line(waiting.get("detail")) or _ASK_KINDS[kind]


def _active_today(session: dict, now: datetime) -> bool:
    seconds = session.get("age_seconds")
    return seconds is not None and (now - timedelta(seconds=seconds)).date() == now.date()


def _recent(stamp: object, now: datetime) -> bool:
    """`stamp` is no later than today and less than SHIPPED_DAYS old."""
    try:
        day = datetime.fromisoformat(str(stamp)[:19]).date()
    except ValueError:
        return False
    return 0 <= (now.date() - day).days < SHIPPED_DAYS


def mark_tested(line_id: str, path: Path | None = None, now: datetime | None = None) -> bool:
    """The user tested a shipped line: write `tested` (a time) on its entry
    in headlines.json, which takes it off the board and tells Head Jeeves.
    `line_id` is the board line's id (a session id, or shipped:<key>).
    False when no shipped entry matches or the file cannot be used."""
    path = path or HEADLINES_PATH
    key = line_id.removeprefix("shipped:")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not key:
        return False
    hit = [k for k, v in data.items() if isinstance(v, dict) and v.get("kind") == "shipped"
           and (k == key or (len(key) >= 6 and (k.startswith(key) or key.startswith(k))))]
    if not hit:
        return False
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    for k in hit:
        data[k]["tested"] = stamp
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return True


def _when(session: dict, now: datetime) -> str:
    """Roughly when, for an In progress line without a headline."""
    state = session.get("state")
    if state == PARKED and session.get("parked_until"):
        try:
            until = datetime.fromisoformat(session["parked_until"])
        except ValueError:
            return "parked"
        return f"parked until {until:%H:%M}" if until.date() == now.date() else f"parked until {until:%a %-d %b}"
    if state == DUE:
        return "back on the list now"
    if state == STALLED:
        return f"no output for {humanize_age(session.get('age_seconds') or 0)}"
    if state == WATCHING:
        return "waiting on a running job"
    return "working now"


def _classify(session: dict, headline: dict | None, now: datetime) -> str | None:
    """Which section a live session's line goes in, or None for none. A
    finished session is never a decision: only a question is."""
    state = session.get("state")
    if headline:
        kind = headline.get("kind")
        if kind == "shipped" and headline.get("tested"):
            return None  # the user has tested it
        if kind == "decision" and state not in (NEEDS_YOU, STALLED, DUE):
            kind = "progress"  # answered: the session is at work again, so the question is stale
            headline.pop("text", None)
        return kind if kind in KINDS else None
    if (session.get("name") or "").startswith(_FIX_PREFIX):
        return None
    if state == NEEDS_YOU and _ask(session):
        return "decision"
    if state in (WORKING, WATCHING, STALLED, PARKED, DUE):
        return "progress"
    # Done, but only Head Jeeves can say it is ready to test and how.
    if state == NEEDS_YOU and session.get("has_transcript") and _active_today(session, now):
        return "finished"
    return None


def _stale(session: dict, kind: str, now: datetime) -> tuple[str, str] | None:
    """(why, words) when a headline of `kind` over this live session is
    stale: why is "limit" or "idle", words say it on the board."""
    if session.get("limit_stop"):
        return "limit", "the session is stopped on a usage limit"
    seconds = session.get("age_seconds") or 0
    if session.get("background_tasks"):
        return None  # a background shell or Monitor runs: it is not idle
    if kind == "progress" and session.get("state") == NEEDS_YOU and seconds >= STALE_IDLE.total_seconds():
        return "idle", f"the session has been idle for {humanize_age(seconds)}"
    return None


def _mark_stale(item: dict, why: str, words: str) -> None:
    item["stale"] = why
    item["stale_words"] = words
    item["when"] = f"stale: {words}"


def stale_lines(found: dict[str, list[dict]], payload: dict, headlines: dict[str, dict]) -> list[dict]:
    """Every stale Head Jeeves line: the marked board lines, plus the
    progress lines of ended sessions, which the board does not show.
    Each is {key, kind, why, words, name, text}: `key` is its entry in
    headlines.json, `name` the session's name or the key's first 8."""
    out = []
    for kind in ("progress", "decision"):
        for item in found.get(kind, []):
            if not item.get("stale"):
                continue
            s = item.get("session") or {}
            key = str(item["id"]).removeprefix("decision:")
            out.append({"key": key, "kind": kind, "why": item["stale"], "words": item["stale_words"],
                        "name": s.get("name") or key[:8], "title": s.get("title") or item["project"],
                        "text": item["text"]})
    live_sessions = payload.get("sessions", [])
    live = {s.get("session_id") for s in live_sessions} | {s.get("short_id") for s in live_sessions} | {s.get("name") for s in live_sessions}
    # A line keyed by something other than a session id (Head Jeeves keys by
    # topic, "progress:event-props") is not over while a live session works
    # in its repo: the key says nothing about whether the session ended.
    # The home repo counts like any other: only Head Jeeves itself, which
    # always sits there, is left out.
    live_repos = {s.get("work_repo") or s.get("repo") for s in live_sessions if not s.get("head_jeeves")} - {None, ""}
    for key, headline in headlines.items():
        if headline.get("repo") in live_repos:
            continue
        if key not in live and headline.get("kind") == "progress" and headline.get("text"):
            out.append({"key": key, "kind": "progress", "why": "ended", "words": "the session has ended",
                        "name": key[:8], "title": str(headline.get("repo") or key[:8]),
                        "text": clean_line(headline["text"], 2 * LINE_CHARS)})
    return out


# A told line that looks fresh for a moment (a session state that flips for
# one scan) is not forgotten until it has stayed fresh this long: one event
# per entry per reason, not one per flip (clavesa-bot-filter, 2026-12-16).
STALE_FORGET_AFTER = timedelta(minutes=10)


def stale_to_tell(stale: list[dict], told: dict[str, str], fresh_since: dict[str, datetime] | None = None,
                  now: datetime | None = None) -> tuple[list[dict], dict[str, str]]:
    """The stale lines Head Jeeves has not heard about for this reason yet,
    and what `told` becomes: a line that has stayed not stale for
    STALE_FORGET_AFTER drops out, so one that goes stale again later is told
    again. `fresh_since` (kept by the caller between calls) holds when each
    told line was first seen not stale."""
    now = now or datetime.now()
    fresh_since = fresh_since if fresh_since is not None else {}
    now_stale = {line["key"]: line["why"] for line in stale}
    new = [line for line in stale if told.get(line["key"]) != line["why"]]
    keep = {}
    for k, v in told.items():
        if now_stale.get(k) == v:
            fresh_since.pop(k, None)
            keep[k] = v
        elif k in now_stale:
            pass  # stale for another reason: told again as that reason
        else:
            since = fresh_since.setdefault(k, now)
            if now - since < STALE_FORGET_AFTER:
                keep[k] = v
    for k in [k for k in fresh_since if k not in told]:
        del fresh_since[k]
    return new, keep


# An open order of the user's: `order:<slug>` in headlines.json, kind
# "order", with `text` (the user's words), `check` (what proves it done)
# and `at` (when it was given). The board never shows it, like a queue:
# entry (its kind is not in KINDS). Head Jeeves deletes it once the check
# has passed. One that stays open over ORDER_OPEN_LIMIT is sent to him as
# one event (overdue_orders), so an order a session could not carry out
# does not end there.
ORDER_KIND = "order"
ORDER_PREFIX = "order:"
ORDER_OPEN_LIMIT = timedelta(hours=24)
# {order key: {"seen": ISO time podbay first saw it, "told": bool}}
ORDERS_TOLD_PATH = STATE_DIR / "orders-told.json"


def _stamp(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return stamp.replace(tzinfo=None) if stamp.tzinfo is None else stamp.astimezone().replace(tzinfo=None)


def overdue_orders(headlines: dict[str, dict], told: dict[str, dict], now: datetime | None = None
                   ) -> tuple[list[dict], dict[str, dict]]:
    """The open orders that have passed ORDER_OPEN_LIMIT and Head Jeeves has
    not heard about yet, each {key, text, check, hours}, and what `told`
    becomes. An order's age runs from its `at`, or from when podbay first
    saw it when `at` is missing or unreadable. An order deleted from the
    file drops out of `told`, so the same key given again later is new."""
    now = now or datetime.now()
    keep: dict[str, dict] = {}
    due: list[dict] = []
    for key, entry in headlines.items():
        if not key.startswith(ORDER_PREFIX) and entry.get("kind") != ORDER_KIND:
            continue
        mark = dict(told.get(key) or {})
        mark.setdefault("seen", now.isoformat(timespec="seconds"))
        since = _stamp(entry.get("at")) or _stamp(mark["seen"]) or now
        if not mark.get("told") and now - since > ORDER_OPEN_LIMIT:
            due.append({"key": key, "text": clean_line(entry.get("text"), 2 * LINE_CHARS),
                        "check": clean_line(str(entry.get("check") or ""), 2 * LINE_CHARS),
                        "hours": int((now - since).total_seconds() // 3600)})
        keep[key] = mark
    return due, keep


def load_orders_told(path: Path | None = None) -> dict[str, dict]:
    try:
        data = json.loads((path or ORDERS_TOLD_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def save_orders_told(told: dict[str, dict], path: Path | None = None) -> None:
    path = path or ORDERS_TOLD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(told, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_told(path: Path | None = None) -> dict[str, str]:
    try:
        data = json.loads((path or STALE_TOLD_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_told(told: dict[str, str], path: Path | None = None) -> None:
    path = path or STALE_TOLD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(told, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _options(headline: dict | None) -> list[str]:
    """A decision's answer buttons: Head Jeeves' optional `options` list,
    each one short line."""
    raw = (headline or {}).get("options")
    if not isinstance(raw, list):
        return []
    return [clean_line(str(o), 60) for o in raw if str(o).strip()][:4]


def collect(payload: dict, now: datetime | None = None, headlines: dict[str, dict] | None = None,
            held: list[dict] | None = None) -> dict[str, list[dict]]:
    """The lines of the board by section (decision, shipped, finished,
    progress), each a dict with a stable `id`, `target`, `project`,
    `text`, `link`, `steps`, `when`, `options` and `asks` (its session
    asks the user something: model.asks_user). `podbay snapshot`
    reads this."""
    now = now or datetime.now()
    headlines = {k: dict(v) for k, v in (headlines or {}).items()}
    sessions = [s for s in payload.get("sessions", []) if not s.get("head_jeeves")]

    found: dict[str, list[dict]] = {kind: [] for kind in _BUCKETS}
    for s in sessions:
        headline = _headline(s, headlines)
        kind = _classify(s, headline, now)
        if kind in WAS_NOW_KINDS and headline and lacks_was_now(headline):
            # The line would show without saying what changed: the session
            # shows as it would with no entry, and Head Jeeves is told.
            if held is not None:
                key = next(k for k in (s.get("session_id"), s.get("short_id")) if k and k in headlines)
                held.append(_held(key, kind, headline))
            headline = None
            kind = _classify(s, None, now)
        if kind is None:
            continue
        item = {"id": s.get("session_id") or s.get("short_id") or s.get("name") or "", "session": s,
                "target": _target(s), "project": _project(s, headline), "link": None, "steps": None, "when": "",
                "options": _options(headline) if kind == "decision" else [],
                "asks": asks_user(s.get("waiting_on"))}
        if headline and headline.get("text"):
            item.update(text=clean_line(headline["text"], 2 * LINE_CHARS), link=headline.get("link"), steps=headline.get("steps"),
                        full=full_text(headline["text"]), **(_was_now(headline) if kind in WAS_NOW_KINDS else {}))
            stale = _stale(s, kind, now) if kind in ("progress", "decision") else None
            if stale:
                _mark_stale(item, *stale)
        else:
            item["text"] = (_ask(s) if kind == "decision" else None) or clean_line(s.get("last_text")) or s.get("title") or ""
            if kind == "finished":
                urls = _URL_RE.findall(s.get("last_text") or "")
                item["link"] = urls[0].rstrip(".,;:") if urls else None
            if kind == "progress":
                item["when"] = _when(s, now)
        found[kind].append(item)

    # A shipped line outlives its session until tested, for SHIPPED_DAYS at most.
    live = {s.get("session_id") for s in sessions} | {s.get("short_id") for s in sessions}
    for key, headline in headlines.items():
        if key not in live and headline.get("kind") == "decision" and headline.get("text"):
            if lacks_was_now(headline):
                if held is not None:
                    held.append(_held(key, "decision", headline))
                continue
            # A decision no live session owns (Head Jeeves' own, or an ended
            # session's) stays until Head Jeeves deletes the entry. Replies
            # and option buttons go to Head Jeeves.
            item = {"id": key if key.startswith("decision:") else f"decision:{key}", "session": {},
                    "target": "Head Jeeves", "project": str(headline.get("repo") or "Head Jeeves"),
                    "when": "", "options": _options(headline), "asks": True,
                    "text": clean_line(headline["text"], 2 * LINE_CHARS),
                    "link": headline.get("link"), "steps": headline.get("steps"),
                    "full": full_text(headline["text"]), **_was_now(headline)}
            if not key.startswith("decision:"):
                _mark_stale(item, "ended", "the session has ended")  # keyed by a session that is gone
            found["decision"].append(item)
            continue
        if key in live or headline.get("kind") != "shipped" or not headline.get("repo") or headline.get("tested"):
            continue
        if _recent(headline.get("at"), now):
            if lacks_was_now(headline):
                if held is not None:
                    held.append(_held(key, "shipped", headline))
                continue
            found["shipped"].append({"id": f"shipped:{key}", "session": {}, "target": _ended_target(str(headline["repo"])),
                                     "project": str(headline["repo"]), "when": "", "options": [], "asks": False,
                                     "text": clean_line(headline["text"], 2 * LINE_CHARS),
                                     "link": headline.get("link"), "steps": headline.get("steps"),
                                     "full": full_text(headline["text"]), **_was_now(headline)})
    return found
