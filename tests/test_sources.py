import json
import os
import time
from datetime import datetime, timedelta, timezone

from podbay.iterm import TabInfo
from podbay.sources import (
    _auto_unpark,
    _cwds_for_pids,
    compute_waiting_on,
    count_running_subagents,
    gather_sessions,
    model_name_from_id,
    newest_limits,
    read_status_snapshots,
    subagent_activity,
    tail_read_transcript,
    transcript_path_for,
)
from podbay.model import WORKING
from podbay.state import StateStore
from pathlib import Path

REPOS = str(Path.home() / "Repositories")


def _line(record: dict) -> str:
    return json.dumps(record)


def _expected_local(ts: str) -> datetime:
    """Mirrors tail_read_transcript's own UTC -> naive local conversion, so
    tests assert the right record was picked without hardcoding a timezone."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone().replace(tzinfo=None)


def test_tail_read_picks_newest_recap_and_prompt(tmp_path):
    records = [
        {"type": "last-prompt", "lastPrompt": "first prompt", "gitBranch": "main"},
        {"type": "system", "subtype": "away_summary", "content": "old recap", "timestamp": "2026-09-09T09:00:00Z"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "an assistant reply"}]}},
        {"type": "last-prompt", "lastPrompt": "second prompt", "gitBranch": "feature/x"},
        {"type": "system", "subtype": "away_summary", "content": "new recap", "timestamp": "2026-09-09T10:00:00Z"},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path, tail_bytes=1024 * 1024)

    assert result["recap"] == "new recap"
    assert result["recap_ts"] == "2026-09-09T10:00:00Z"
    assert result["last_prompt"] == "second prompt"
    assert result["git_branch"] == "feature/x"


def test_tail_read_falls_back_to_last_assistant_text_when_no_recap(tmp_path):
    records = [
        {"type": "last-prompt", "lastPrompt": "hello"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "first answer"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "final answer"}]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["recap"] == "final answer"
    assert result["last_assistant_text"] == "final answer"


def test_tail_read_drops_partial_first_line_when_truncated(tmp_path):
    good = {"type": "last-prompt", "lastPrompt": "kept"}
    records = [good] * 50
    path = tmp_path / "session.jsonl"
    # Prepend a deliberately huge junk line that will get split by the seek.
    junk_prefix = "x" * 200
    content = junk_prefix + "\n" + "\n".join(_line(r) for r in records) + "\n"
    path.write_text(content)

    # tail_bytes small enough to land inside the junk line, forcing a partial
    # first line that must be dropped rather than fail to parse.
    result = tail_read_transcript(path, tail_bytes=len(content) - 50)

    assert result["last_prompt"] == "kept"


def test_transcript_path_for_direct_hit(tmp_path):
    projects_dir = tmp_path / "projects"
    slug_dir = projects_dir / "-Users-me-jeeves"
    slug_dir.mkdir(parents=True)
    session_file = slug_dir / "abc-123.jsonl"
    session_file.write_text("{}\n")

    found = transcript_path_for(f"{REPOS}/jeeves", "abc-123", projects_dir)

    assert found == session_file


def test_transcript_path_for_falls_back_to_glob(tmp_path):
    projects_dir = tmp_path / "projects"
    other_slug_dir = projects_dir / "-some-other-cwd"
    other_slug_dir.mkdir(parents=True)
    session_file = other_slug_dir / "xyz-789.jsonl"
    session_file.write_text("{}\n")

    # cwd doesn't match where the file actually lives; glob fallback should
    # still find it by session id.
    found = transcript_path_for(f"{REPOS}/jeeves", "xyz-789", projects_dir)

    assert found == session_file


def test_transcript_path_for_no_match_returns_none(tmp_path):
    projects_dir = tmp_path / "projects"
    projects_dir.mkdir()

    found = transcript_path_for(f"{REPOS}/jeeves", "nope", projects_dir)

    assert found is None


def test_tail_read_last_turn_end_turn(tmp_path):
    records = [
        {"type": "user", "timestamp": "2026-09-09T09:00:00Z", "message": {"content": "hi"}},
        {
            "type": "assistant",
            "timestamp": "2026-09-09T09:05:00Z",
            "message": {
                "content": [{"type": "text", "text": "done"}],
                "stop_reason": "end_turn",
            },
        },
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] == "end_turn"
    assert result["last_turn_ts"] == _expected_local("2026-09-09T09:05:00Z")


def test_tail_read_last_turn_in_progress_on_tool_use(tmp_path):
    records = [
        {
            "type": "assistant",
            "timestamp": "2026-09-09T09:10:00Z",
            "message": {
                "content": [{"type": "tool_use", "name": "Bash", "input": {}}],
                "stop_reason": "tool_use",
            },
        },
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] == "in_progress"
    assert result["last_turn_ts"] == _expected_local("2026-09-09T09:10:00Z")


def test_tail_read_last_turn_in_progress_on_trailing_user_record(tmp_path):
    # A user record after a completed assistant turn means a prompt (or a
    # tool result) is sitting there awaiting the model.
    records = [
        {
            "type": "assistant",
            "timestamp": "2026-09-09T09:00:00Z",
            "message": {"content": [{"type": "text", "text": "answer"}], "stop_reason": "end_turn"},
        },
        {"type": "user", "timestamp": "2026-09-09T09:15:00Z", "message": {"content": "next question"}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] == "in_progress"
    assert result["last_turn_ts"] == _expected_local("2026-09-09T09:15:00Z")


def test_tail_read_last_turn_none_when_only_sidechain_records(tmp_path):
    records = [
        {
            "type": "assistant",
            "isSidechain": True,
            "timestamp": "2026-09-09T09:00:00Z",
            "message": {"content": [{"type": "text", "text": "sidechain"}], "stop_reason": "end_turn"},
        },
        {
            "type": "user",
            "isSidechain": True,
            "timestamp": "2026-09-09T09:01:00Z",
            "message": {"content": "sidechain question"},
        },
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] is None
    assert result["last_turn_ts"] is None


def test_tail_read_last_turn_ignores_later_sidechain_record(tmp_path):
    records = [
        {
            "type": "assistant",
            "timestamp": "2026-09-09T09:00:00Z",
            "message": {"content": [{"type": "text", "text": "real answer"}], "stop_reason": "end_turn"},
        },
        {
            "type": "assistant",
            "isSidechain": True,
            "timestamp": "2026-09-09T09:30:00Z",
            "message": {"content": [{"type": "text", "text": "sidechain noise"}], "stop_reason": "end_turn"},
        },
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] == "end_turn"
    assert result["last_turn_ts"] == _expected_local("2026-09-09T09:00:00Z")


def test_tail_read_last_turn_none_when_no_user_or_assistant_records(tmp_path):
    records = [
        {"type": "last-prompt", "lastPrompt": "hello"},
        {"type": "system", "subtype": "away_summary", "content": "recap", "timestamp": "2026-09-09T09:00:00Z"},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] is None
    assert result["last_turn_ts"] is None


def _write_snapshot(path, session_id, ctx_pct=None, five=None, week=None):
    data = {"session_id": session_id}
    if ctx_pct is not None:
        data["context_window"] = {"used_percentage": ctx_pct}
    rate_limits = {}
    if five is not None:
        rate_limits["five_hour"] = five
    if week is not None:
        rate_limits["seven_day"] = week
    if rate_limits:
        data["rate_limits"] = rate_limits
    path.write_text(json.dumps(data))


def test_read_status_snapshots_two_sessions(tmp_path):
    _write_snapshot(
        tmp_path / "sess-a.json",
        "sess-a",
        ctx_pct=47,
        five={"used_percentage": 32, "resets_at": 1234567890},
        week={"used_percentage": 61, "resets_at": 1234999999},
    )
    _write_snapshot(tmp_path / "sess-b.json", "sess-b", ctx_pct=12)

    result = read_status_snapshots(tmp_path)

    assert set(result) == {"sess-a", "sess-b"}
    assert result["sess-a"]["context_pct"] == 47
    assert result["sess-a"]["five_pct"] == 32
    assert result["sess-a"]["five_resets_at"] == 1234567890
    assert result["sess-a"]["week_pct"] == 61
    assert result["sess-a"]["week_resets_at"] == 1234999999
    assert "mtime" in result["sess-a"]

    assert result["sess-b"]["context_pct"] == 12
    assert result["sess-b"]["five_pct"] is None
    assert result["sess-b"]["week_pct"] is None


def test_read_status_snapshots_missing_dir_returns_empty(tmp_path):
    assert read_status_snapshots(tmp_path / "nope") == {}


def test_read_status_snapshots_prunes_old_files(tmp_path):
    old_path = tmp_path / "sess-old.json"
    _write_snapshot(old_path, "sess-old", ctx_pct=50)
    fresh_path = tmp_path / "sess-fresh.json"
    _write_snapshot(fresh_path, "sess-fresh", ctx_pct=10)

    old_time = time.time() - 15 * 86400  # older than SNAPSHOT_PRUNE_AFTER_DAYS (14)
    os.utime(old_path, (old_time, old_time))

    result = read_status_snapshots(tmp_path)

    assert "sess-old" not in result
    assert "sess-fresh" in result
    assert not old_path.exists()  # pruned from disk, not just skipped
    assert fresh_path.exists()


def _snap(model=None, five_pct=None, five_resets_at=None, week_pct=None, week_resets_at=None, mtime=0.0):
    return {
        "model": model,
        "five_pct": five_pct,
        "five_resets_at": five_resets_at,
        "week_pct": week_pct,
        "week_resets_at": week_resets_at,
        "mtime": mtime,
    }


def test_newest_limits_five_hour_uses_newest_snapshot():
    snapshots = {
        "a": _snap(model="Opus 5", five_pct=10, five_resets_at=100, mtime=1),
        "b": _snap(model="Fable 5.1", five_pct=53, five_resets_at=200, mtime=2),
    }
    limits = newest_limits(snapshots)
    assert limits["five_pct"] == 53
    assert limits["five_resets_at"] == 200


def test_newest_limits_week_uses_newest_snapshot():
    snapshots = {
        "a": _snap(model="Opus 5", week_pct=8, week_resets_at=100, mtime=1),
        "b": _snap(model="Fable 5.1", week_pct=34, week_resets_at=200, mtime=2),
    }
    limits = newest_limits(snapshots)
    assert limits["week_pct"] == 34
    assert limits["week_resets_at"] == 200


def test_newest_limits_snapshot_with_only_one_figure_does_not_clobber_the_other():
    # A snapshot often carries only one of the two figures; a newer snapshot
    # with only a five-hour reading must not blank out an older week reading.
    snapshots = {
        "older": _snap(model="Opus 5", week_pct=34, week_resets_at=200, mtime=1),
        "newer": _snap(model="Opus 5", five_pct=53, five_resets_at=100, mtime=2),
    }
    limits = newest_limits(snapshots)
    assert limits["five_pct"] == 53
    assert limits["five_resets_at"] == 100
    assert limits["week_pct"] == 34
    assert limits["week_resets_at"] == 200


def test_newest_limits_blank_when_nothing_known():
    assert newest_limits({}) == {
        "five_pct": None,
        "five_resets_at": None,
        "week_pct": None,
        "week_resets_at": None,
    }


# -- auto-unpark: a turn after the due time clears the park -------------------


def test_auto_unpark_clears_expired_park_after_later_turn(tmp_path):
    store = StateStore(tmp_path / "state.json")
    due = datetime(2026, 9, 10, 9, 0)
    store.set_parked("s1", due)
    saved = _auto_unpark(store, "s1", due + timedelta(minutes=5))
    assert saved.parked_until is None
    assert StateStore(tmp_path / "state.json").get("s1").parked_until is None


def test_auto_unpark_keeps_park_when_turn_precedes_due(tmp_path):
    store = StateStore(tmp_path / "state.json")
    due = datetime(2026, 9, 12, 9, 0)
    store.set_parked("s1", due)
    saved = _auto_unpark(store, "s1", due - timedelta(hours=3))
    assert saved.parked_until == due


def test_auto_unpark_noop_without_park_or_turn(tmp_path):
    store = StateStore(tmp_path / "state.json")
    assert _auto_unpark(store, "s1", None).parked_until is None
    store.set_parked("s2", datetime(2026, 9, 10, 9, 0))
    assert _auto_unpark(store, "s2", None).parked_until == datetime(2026, 9, 10, 9, 0)


# -- subagent activity: a background agent keeps the session working ----------


def _agent_records(last_stop_reason: str):
    return [
        {"type": "user", "isSidechain": True, "timestamp": "2026-09-10T07:00:00Z", "message": {"content": "task"}},
        {
            "type": "assistant",
            "isSidechain": True,
            "timestamp": "2026-09-10T07:10:00Z",
            "message": {
                "content": [{"type": "text", "text": "done"} if last_stop_reason == "end_turn" else {"type": "tool_use", "name": "Bash"}],
                "stop_reason": last_stop_reason,
            },
        },
    ]


def _write_session_with_agent(tmp_path, agent_stop_reason, agent_mtime=None):
    main = tmp_path / "s1.jsonl"
    main.write_text(_line({"type": "assistant", "timestamp": "2026-09-10T07:00:30Z",
                           "message": {"content": [{"type": "text", "text": "running"}], "stop_reason": "end_turn"}}) + "\n")
    sub_dir = tmp_path / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    agent = sub_dir / "agent-abc.jsonl"
    agent.write_text("\n".join(_line(r) for r in _agent_records(agent_stop_reason)) + "\n")
    if agent_mtime is not None:
        os.utime(agent, (agent_mtime, agent_mtime))
    return main


def test_tail_read_include_sidechain_reads_subagent_records(tmp_path):
    path = tmp_path / "agent.jsonl"
    path.write_text("\n".join(_line(r) for r in _agent_records("tool_use")) + "\n")
    assert tail_read_transcript(path)["last_turn"] is None
    assert tail_read_transcript(path, include_sidechain=True)["last_turn"] == "in_progress"


def test_subagent_activity_in_progress_agent(tmp_path):
    main = _write_session_with_agent(tmp_path, "tool_use")
    main_ts = _expected_local("2026-09-10T07:00:30Z")
    assert subagent_activity(main, "s1", main_ts) == ("in_progress", _expected_local("2026-09-10T07:10:00Z"))


def test_subagent_activity_finished_agent_is_none(tmp_path):
    main = _write_session_with_agent(tmp_path, "end_turn")
    assert subagent_activity(main, "s1", _expected_local("2026-09-10T07:00:30Z")) is None


def test_subagent_activity_skips_file_older_than_main_turn(tmp_path):
    main = _write_session_with_agent(tmp_path, "tool_use", agent_mtime=time.time() - 3600)
    assert subagent_activity(main, "s1", datetime.now()) is None


def test_subagent_activity_ignores_agents_when_main_turn_unknown(tmp_path):
    main = _write_session_with_agent(tmp_path, "tool_use")
    assert subagent_activity(main, "s1", None) is None


def test_tail_read_window_grows_past_a_record_larger_than_it(tmp_path):
    """The newest record (a tool result with a screenshot) is bigger than the
    window: the turn must still be found, not read as no turn at all."""
    records = [
        {"type": "user", "timestamp": "2026-09-09T09:00:00Z", "message": {"content": "hi"}},
        {"type": "user", "timestamp": "2026-09-09T09:05:00Z",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x" * 3000}]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path, tail_bytes=1024)

    assert result["last_turn"] == "in_progress"
    assert result["last_turn_ts"] == _expected_local("2026-09-09T09:05:00Z")


def test_stale_subagent_does_not_stall_a_session_whose_newest_record_is_huge(tmp_path):
    """Regression: a 1 MB newest record hid the main turn, so a subagent left
    in progress hours ago set last_turn_ts and HAL said 576 minutes of silence."""
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    projects = tmp_path / "projects"
    slug = projects / "-tmp"
    slug.mkdir(parents=True)
    _write_registry_entry(sessions_dir, "s1", os.getpid(), status="busy")
    now = datetime.now().astimezone()
    stamp = lambda dt: dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    main_records = [
        {"type": "assistant", "timestamp": stamp(now - timedelta(minutes=1)),
         "message": {"content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn"}},
        {"type": "user", "timestamp": stamp(now),
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "y" * (600 * 1024)}]}},
    ]
    (slug / "s1.jsonl").write_text("\n".join(_line(r) for r in main_records) + "\n")
    sub_dir = slug / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    old = now - timedelta(hours=9)
    (sub_dir / "agent-old.jsonl").write_text(_line(
        {"type": "assistant", "isSidechain": True, "timestamp": stamp(old),
         "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {}}], "stop_reason": "tool_use"}}) + "\n")

    sessions = gather_sessions(StateStore(tmp_path / "state.json"), _FakeLister({}), sessions_dir=sessions_dir,
                               projects_dir=projects, status_snapshots={})
    s = next(x for x in sessions if x.session_id == "s1")

    assert s.last_turn == "in_progress"
    assert abs((s.last_turn_ts - datetime.now()).total_seconds()) < 120
    assert s.derive_status(datetime.now()) == "working"


def test_subagent_activity_no_subagents_dir(tmp_path):
    main = tmp_path / "s1.jsonl"
    main.write_text("")
    assert subagent_activity(main, "s1", None) is None


# -- seen_at: the current iTerm tab marks a finished answer as seen ----------


def test_mark_seen_if_unread_writes_once(tmp_path):
    from podbay.sources import _mark_seen_if_unread

    store = StateStore(tmp_path / "state.json")
    transcript = {"last_turn": "end_turn", "last_turn_ts": datetime(2026, 9, 1, 9, 0)}
    saved = _mark_seen_if_unread(store, "s1", transcript, lambda: True)
    assert saved.seen_at is not None and saved.seen_at > transcript["last_turn_ts"]
    first = saved.seen_at
    assert _mark_seen_if_unread(store, "s1", transcript, lambda: True).seen_at == first
    assert StateStore(tmp_path / "state.json").get("s1").seen_at == first


def test_mark_seen_if_unread_ignores_in_progress(tmp_path):
    from podbay.sources import _mark_seen_if_unread

    store = StateStore(tmp_path / "state.json")
    transcript = {"last_turn": "in_progress", "last_turn_ts": datetime(2026, 9, 11, 9, 0)}
    assert _mark_seen_if_unread(store, "s1", transcript).seen_at is None


def _finished_session_in_current_tab(tmp_path, user_present=None):
    """One session whose turn ended, in the tab that is current in iTerm2."""
    sessions_dir = tmp_path / "sessions"
    projects = tmp_path / "projects"
    (projects / "-tmp").mkdir(parents=True)
    pid = os.getpid()
    _write_registry_entry(sessions_dir, "s1", pid)
    (projects / "-tmp" / "s1.jsonl").write_text(_line(
        {"type": "assistant", "timestamp": "2026-10-23T17:15:00Z",
         "message": {"content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn"}}) + "\n")
    tab = TabInfo(tty="/dev/ttys002", tab_id="t2", title="claude")
    tab.selected = True
    store = StateStore(tmp_path / "state.json")
    kwargs = {"user_present": user_present} if user_present is not None else {}
    sessions = gather_sessions(store, _FakeLister({"/dev/ttys002": tab}, tabs_by_pid={pid: tab}),
                               sessions_dir=sessions_dir, projects_dir=projects, status_snapshots={},
                               pid_by_tty=lambda: {"/dev/ttys002": pid}, cwd_by_pids=lambda _p: {}, **kwargs)
    return next(x for x in sessions if x.session_id == "s1"), store


def test_current_tab_with_nobody_at_the_mac_stays_unread(tmp_path, monkeypatch):
    """Regression (hiisi-stamina, 2026-10-23): the session `podbay open` had
    just started in a new window was the current tab all night. Its finish
    was marked seen with nobody at the Mac, so HAL raised no finished event
    and Head Jeeves never heard of it."""
    from podbay import machine

    monkeypatch.setattr(machine, "user_present", lambda: False)
    s, store = _finished_session_in_current_tab(tmp_path)
    assert s.unread is True
    assert store.get("s1").seen_at is None


def test_current_tab_with_the_user_at_the_mac_is_seen(tmp_path):
    s, store = _finished_session_in_current_tab(tmp_path, user_present=lambda: True)
    assert s.unread is False
    assert store.get("s1").seen_at is not None


# -- model name ---------------------------------------------------------------


def test_model_name_from_id_variants():
    assert model_name_from_id("claude-fable-5-1") == "Fable 5.1"
    assert model_name_from_id("claude-sonnet-5") == "Sonnet 5"
    assert model_name_from_id("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert model_name_from_id(None) is None


def test_tail_read_picks_model_id_from_assistant_record(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(_line({"type": "assistant", "timestamp": "2026-09-10T07:00:00Z",
                           "message": {"model": "claude-fable-5-1", "content": [], "stop_reason": "end_turn"}}) + "\n")
    assert tail_read_transcript(path)["model_id"] == "claude-fable-5-1"


def test_read_status_snapshots_model_and_effort(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"session_id": "s", "model": {"id": "claude-fable-5-1", "display_name": "Fable 5.1"},
                                "effort": {"level": "high"}}))
    result = read_status_snapshots(tmp_path)
    assert result["s"]["model"] == "Fable 5.1"
    assert result["s"]["effort"] == "high"


# -- gather_sessions: left join with every iTerm2 pane ------------------------


class _FakeLister:
    """Stands in for iterm.ItermLister without shelling out to osascript:
    same public surface (tabs, windows, tabs_for_pids) gather_sessions calls."""

    def __init__(self, tabs_by_tty: dict, tabs_by_pid: dict | None = None, windows: dict | None = None):
        self._tabs_by_tty = tabs_by_tty
        self._tabs_by_pid = tabs_by_pid or {}
        self._windows = windows or {}

    def tabs(self, force: bool = False) -> dict:
        return self._tabs_by_tty

    def windows(self, force: bool = False) -> dict:
        return self._windows

    def tabs_for_pids(self, pids: list[int]) -> dict:
        return {pid: self._tabs_by_pid.get(pid) for pid in pids}


def _write_registry_entry(sessions_dir, session_id, pid, cwd="/tmp", status="idle"):
    sessions_dir.mkdir(parents=True, exist_ok=True)
    (sessions_dir / f"{pid}.json").write_text(json.dumps({
        "sessionId": session_id, "pid": pid, "cwd": cwd, "name": session_id,
        "nameSource": "derived", "status": status,
    }))


def test_gather_sessions_unmatched_pane_becomes_shell_row(tmp_path):
    sessions_dir = tmp_path / "sessions"  # left empty: no registry entries
    projects_dir = tmp_path / "projects"
    lister = _FakeLister({"/dev/ttys001": TabInfo(tty="/dev/ttys001", tab_id="t1", title="zsh")})

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        lister,
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {"/dev/ttys001": 4242},
        cwd_by_pids=lambda pids: {4242: "/Users/me/project"} if 4242 in pids else {},
    )

    assert len(sessions) == 1
    s = sessions[0]
    assert s.is_shell is True
    assert s.session_id == "tty:/dev/ttys001"
    assert s.pid == 4242
    assert s.cwd == "/Users/me/project"
    assert s.tty == "/dev/ttys001"
    assert s.has_transcript is False
    assert s.name == "zsh"
    assert s.window_id is None  # TabInfo without window_id yet: getattr falls back


def test_gather_sessions_pane_matching_live_session_not_duplicated(tmp_path):
    sessions_dir = tmp_path / "sessions"
    projects_dir = tmp_path / "projects"
    pid = os.getpid()  # a pid _pid_alive will consider live
    _write_registry_entry(sessions_dir, "s1", pid)
    tab = TabInfo(tty="/dev/ttys002", tab_id="t2", title="claude")
    lister = _FakeLister({"/dev/ttys002": tab}, tabs_by_pid={pid: tab})

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        lister,
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {"/dev/ttys002": pid},
        cwd_by_pids=lambda pids: {},
    )

    assert len(sessions) == 1
    assert sessions[0].session_id == "s1"
    assert sessions[0].is_shell is False


def test_gather_sessions_cwd_lookup_failure_is_graceful(tmp_path):
    sessions_dir = tmp_path / "sessions"
    projects_dir = tmp_path / "projects"
    lister = _FakeLister({"/dev/ttys003": TabInfo(tty="/dev/ttys003", tab_id="t3", title="bash")})

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        lister,
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {"/dev/ttys003": 9999},
        cwd_by_pids=lambda pids: {},  # simulates lsof failing/finding nothing
    )

    assert len(sessions) == 1
    assert sessions[0].pid == 9999
    assert sessions[0].cwd == ""


def test_cwds_for_pids_subprocess_failure_returns_empty(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("no lsof")

    monkeypatch.setattr("podbay.sources.subprocess.run", boom)
    assert _cwds_for_pids([123]) == {}


def test_busy_ttys_flags_foreground_commands_only(monkeypatch):
    from podbay import sources

    output = "\n".join([
        "ttys000 Ss+ -zsh",          # idle shell: free
        "ttys001 S+ claude",          # foreground command: busy
        "ttys002 S node",             # background, not the foreground group: free
        "??      Ss  launchd",        # no tty at all
        "garbage",
    ])

    class _Result:
        stdout = output

    monkeypatch.setattr(sources.subprocess, "run", lambda *_a, **_k: _Result())
    assert sources.busy_ttys() == {"/dev/ttys001"}


def test_shell_session_carries_the_window_number(monkeypatch, tmp_path):
    from podbay import iterm as iterm_mod
    from podbay import sources
    from podbay.state import StateStore

    tab = iterm_mod.TabInfo(
        tty="/dev/ttys004", tab_id="A", title="(-zsh)", window_id="281", tab_index=1, path=f"{REPOS}/jeeves"
    )
    windows = {"281": iterm_mod.WindowInfo(window_id="281", bounds=(0, 0, 100, 100), tab_count=1, number=12)}
    lister = _FakeLister({"/dev/ttys004": tab}, windows=windows)

    sessions = sources.gather_sessions(
        StateStore(tmp_path / "s.json"),
        lister,
        sessions_dir=tmp_path / "none",
        projects_dir=tmp_path / "proj",
        status_snapshots={},
        pid_by_tty=lambda: {"/dev/ttys004": 4242},
        cwd_by_pids=lambda _pids: {},
    )

    assert [s.window_number for s in sessions] == [12]
    assert sessions[0].cwd == f"{REPOS}/jeeves"


# -- repos touched/edited and waiting_on (ported from the coordinator inventory) --


def test_tail_read_transcript_collects_repos_and_waiting_on(tmp_path):
    records = [
        {
            "type": "assistant",
            "timestamp": "2026-09-18T09:00:00Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use", "id": "tu1", "name": "Bash",
                        "input": {"command": f"ls {REPOS}/data-platform/x"},
                    },
                    {
                        "type": "tool_use", "id": "tu2", "name": "Edit",
                        "input": {"file_path": f"{REPOS}/jeeves/TODO.md", "old_string": "a", "new_string": "b"},
                    },
                    {
                        "type": "tool_use", "id": "tu3", "name": "AskUserQuestion",
                        "input": {"questions": [{"question": "Which repo?"}]},
                    },
                ],
                "stop_reason": "tool_use",
            },
        },
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["repos_touched"] == {"data-platform", "jeeves"}
    assert result["repos_edited"] == {"jeeves"}
    assert result["resolved_tool_use_ids"] == set()
    assert result["newest_assistant"]["stop_reason"] == "tool_use"
    assert {b["name"] for b in result["newest_assistant"]["tool_uses"]} == {"Bash", "Edit", "AskUserQuestion"}

    waiting = compute_waiting_on(result, "idle", 5.0, 0)
    assert waiting == {"kind": "ask_user_question", "detail": "Which repo?"}


def test_compute_waiting_on_permission_when_idle_past_threshold():
    transcript = {
        "newest_assistant": {
            "stop_reason": "tool_use",
            "text": "",
            "tool_uses": [{"id": "tu1", "name": "Bash", "input": {"command": "ls /tmp"}}],
        },
        "resolved_tool_use_ids": set(),
    }
    assert compute_waiting_on(transcript, "idle", 5.0, 0) == {"kind": "permission", "detail": "Bash: ls /tmp"}
    assert compute_waiting_on(transcript, "busy", 5.0, 0) is None
    assert compute_waiting_on(transcript, "idle", 0.5, 0) is None


def test_compute_waiting_on_question_text_when_turn_ended_with_trailing_question():
    transcript = {
        "newest_assistant": {"stop_reason": "end_turn", "text": "Done. Should I proceed?", "tool_uses": []},
        "resolved_tool_use_ids": set(),
    }
    assert compute_waiting_on(transcript, "idle", None, 0) == {"kind": "question_text", "detail": "Should I proceed?"}


def test_compute_waiting_on_subagents_running_fallback():
    transcript = {"newest_assistant": None, "resolved_tool_use_ids": set()}
    assert compute_waiting_on(transcript, "idle", None, 2) == {"kind": "subagents_running", "detail": "2"}
    assert compute_waiting_on(transcript, "idle", None, 0) is None


def test_count_running_subagents_counts_files_newer_than_cutoff(tmp_path):
    slug_dir = tmp_path
    sub_dir = slug_dir / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    old = sub_dir / "old.jsonl"
    new = sub_dir / "new.jsonl"
    old.write_text("{}\n")
    new.write_text("{}\n")
    cutoff = old.stat().st_mtime + 10
    os.utime(new, (cutoff + 5, cutoff + 5))

    count = count_running_subagents(slug_dir, "s1", datetime.fromtimestamp(cutoff))

    assert count == 1


def _resume_records(agent_id: str, notified: bool = False) -> list[dict]:
    records = [
        {"type": "assistant", "timestamp": "2026-09-10T07:00:00Z",
         "message": {"content": [{"type": "tool_use", "id": "tu9", "name": "SendMessage",
                                  "input": {"to": agent_id, "message": "one more thing"}}],
                     "stop_reason": "tool_use"}},
        {"type": "user", "timestamp": "2026-09-10T07:00:01Z",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "tu9", "content": "ok"}]},
         "toolUseResult": {"success": True, "message": f"Resuming agent {agent_id[:7]}", "resumedAgentId": agent_id}},
        {"type": "assistant", "timestamp": "2026-09-10T07:00:05Z",
         "message": {"content": [{"type": "text", "text": "Sent."}], "stop_reason": "end_turn"}},
    ]
    if notified:
        records.append({"type": "user", "timestamp": "2026-09-10T07:05:00Z",
                        "message": {"content": f"<task-notification>\n<task-id>{agent_id}</task-id>\n"
                                               "<status>completed</status></task-notification>"}})
    return records


def test_tail_read_notes_an_agent_resumed_by_send_message(tmp_path):
    path = tmp_path / "s1.jsonl"
    path.write_text("\n".join(_line(r) for r in _resume_records("a1b2c3d4e5")) + "\n")
    assert set(tail_read_transcript(path)["resumed_agents"]) == {"a1b2c3d4e5"}


def test_tail_read_forgets_a_resumed_agent_once_it_reports(tmp_path):
    path = tmp_path / "s1.jsonl"
    path.write_text("\n".join(_line(r) for r in _resume_records("a1b2c3d4e5", notified=True)) + "\n")
    assert tail_read_transcript(path)["resumed_agents"] == {}


def test_count_running_subagents_counts_a_resumed_agent_not_yet_writing(tmp_path):
    sub_dir = tmp_path / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    agent = sub_dir / "agent-a1.jsonl"
    agent.write_text("{}\n")
    resumed_at = datetime.now()
    os.utime(agent, (resumed_at.timestamp() - 600, resumed_at.timestamp() - 600))
    main_turn_ended = resumed_at + timedelta(seconds=5)

    assert count_running_subagents(tmp_path, "s1", main_turn_ended, {"a1": resumed_at}) == 1
    # A claude restart since the resume killed the agent.
    restarted = resumed_at + timedelta(seconds=1)
    assert count_running_subagents(tmp_path, "s1", main_turn_ended, {"a1": resumed_at}, started_at=restarted) == 0
    later = resumed_at + timedelta(hours=7)
    assert count_running_subagents(tmp_path, "s1", main_turn_ended, {"a1": resumed_at}, now=later) == 0


def test_gather_sessions_a_resumed_agent_that_went_quiet_keeps_the_session_working(tmp_path):
    # raide-build-3d-2 on 2026-10-07: the orchestrator resumed a subagent
    # with SendMessage and ended its turn to wait. The subagent wrote its
    # first record before the main turn ended, then ran a long tool call
    # and wrote nothing. The resume stopped counting at that first record
    # and the file was older than the main turn's end, so the session read
    # as finished and Head Jeeves got a false finished event.
    sessions_dir = tmp_path / "sessions"
    projects_dir = tmp_path / "projects"
    _write_registry_entry(sessions_dir, "s1", os.getpid(), cwd=f"{REPOS}/jeeves", status="busy")
    slug_dir = projects_dir / "-Users-me-jeeves"
    slug_dir.mkdir(parents=True)
    agent_id = "a10ca55c7a5ea4065"

    def iso(dt):
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    resumed = datetime.now() - timedelta(minutes=2)
    records = [
        {"type": "assistant", "timestamp": iso(resumed - timedelta(seconds=1)), "cwd": f"{REPOS}/jeeves",
         "message": {"id": "m1", "content": [{"type": "tool_use", "id": "tu9", "name": "SendMessage",
                                              "input": {"to": agent_id, "message": "make them bolder"}}],
                     "stop_reason": "tool_use"}},
        {"type": "user", "timestamp": iso(resumed),
         "message": {"content": [{"type": "tool_result", "tool_use_id": "tu9", "content": "ok"}]},
         "toolUseResult": {"success": True, "message": "Resuming agent a10ca55", "resumedAgentId": agent_id}},
        {"type": "assistant", "timestamp": iso(resumed + timedelta(seconds=10)),
         "message": {"id": "m2", "content": [{"type": "text", "text": "I'll wait for the subagent's "
                                              "notification rather than poll."}],
                     "stop_reason": "end_turn"}},
    ]
    (slug_dir / "s1.jsonl").write_text("\n".join(_line(r) for r in records) + "\n")
    agent = slug_dir / "s1" / "subagents" / f"agent-{agent_id}.jsonl"
    agent.parent.mkdir(parents=True)
    agent.write_text("{}\n")
    first_write = (resumed + timedelta(seconds=2)).timestamp()
    os.utime(agent, (first_write, first_write))

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        _FakeLister({}),
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {},
        cwd_by_pids=lambda pids: {},
    )

    s = sessions[0]
    assert s.turn_ended is True
    assert s.subagents_running == 1
    assert s.waiting_on == {"kind": "subagents_running", "detail": "1"}
    assert s.derive_status(datetime.now()) == WORKING


def test_count_running_subagents_counts_a_resumed_agent_once(tmp_path):
    sub_dir = tmp_path / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    agent = sub_dir / "agent-a1.jsonl"
    agent.write_text("{}\n")
    resumed_at = datetime.now() - timedelta(seconds=30)
    main_turn_ended = resumed_at + timedelta(seconds=5)

    assert count_running_subagents(tmp_path, "s1", main_turn_ended, {"a1": resumed_at}) == 1


def _launch_records(agent_id: str, launched: datetime, notified: bool = False) -> list[dict]:
    """An orchestrator launches a background Agent, then ends its turn to
    wait for it (raide-build-3d-2 on 2026-10-07)."""
    def iso(dt):
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    records = [
        {"type": "assistant", "timestamp": iso(launched), "cwd": f"{REPOS}/jeeves",
         "message": {"id": "m1", "content": [{"type": "tool_use", "id": "tu1", "name": "Agent",
                                              "input": {"description": "sim", "run_in_background": True}}],
                     "stop_reason": "tool_use"}},
        {"type": "user", "timestamp": iso(launched + timedelta(seconds=1)),
         "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "launched"}]},
         "toolUseResult": {"isAsync": True, "status": "async_launched", "agentId": agent_id}},
        {"type": "assistant", "timestamp": iso(launched + timedelta(seconds=30)),
         "message": {"id": "m2", "content": [{"type": "text", "text": "ADR 0003 is committed. "
                                              "I'm waiting for the sim piece before briefing the renderer."}],
                     "stop_reason": "end_turn"}},
    ]
    if notified:
        records.append({"type": "user", "timestamp": iso(launched + timedelta(minutes=20)),
                        "message": {"content": f"<task-notification>\n<task-id>{agent_id}</task-id>\n"
                                               "<status>completed</status></task-notification>"}})
    return records


def test_tail_read_notes_a_launched_background_agent_until_it_reports(tmp_path):
    path = tmp_path / "s1.jsonl"
    launched = datetime.now() - timedelta(minutes=5)
    path.write_text("\n".join(_line(r) for r in _launch_records("a7fa564ac2aac1a82", launched)) + "\n")
    assert set(tail_read_transcript(path)["launched_agents"]) == {"a7fa564ac2aac1a82"}

    path.write_text("\n".join(_line(r) for r in _launch_records("a7fa564ac2aac1a82", launched, notified=True)) + "\n")
    assert tail_read_transcript(path)["launched_agents"] == {}


def test_count_running_subagents_drops_launches_before_a_restart_or_too_old(tmp_path):
    now = datetime.now()
    launched = {"a1": now - timedelta(minutes=5)}
    assert count_running_subagents(tmp_path, "s1", now, launched_agents=launched) == 1
    # A claude restart since the launch killed the agent.
    assert count_running_subagents(tmp_path, "s1", now, launched_agents=launched, started_at=now - timedelta(minutes=1)) == 0
    assert count_running_subagents(tmp_path, "s1", now, launched_agents=launched, now=now + timedelta(hours=7)) == 0


def test_gather_sessions_a_quiet_background_agent_keeps_the_session_working(tmp_path):
    # The main turn ended after the launch, and the subagent has written
    # nothing since (a long tool call or a long reply): its file is older
    # than the main turn's end. That read as finished and sent Head Jeeves
    # a false finished event.
    sessions_dir = tmp_path / "sessions"
    projects_dir = tmp_path / "projects"
    _write_registry_entry(sessions_dir, "s1", os.getpid(), cwd=f"{REPOS}/jeeves", status="busy")
    slug_dir = projects_dir / "-Users-me-jeeves"
    slug_dir.mkdir(parents=True)
    launched = datetime.now() - timedelta(minutes=2)
    (slug_dir / "s1.jsonl").write_text("\n".join(_line(r) for r in _launch_records("a7fa564ac2aac1a82", launched)) + "\n")
    agent = slug_dir / "s1" / "subagents" / "agent-a7fa564ac2aac1a82.jsonl"
    agent.parent.mkdir(parents=True)
    agent.write_text("{}\n")
    quiet_since = (launched + timedelta(seconds=10)).timestamp()
    os.utime(agent, (quiet_since, quiet_since))

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        _FakeLister({}),
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {},
        cwd_by_pids=lambda pids: {},
    )

    s = sessions[0]
    assert s.turn_ended is True
    assert s.subagents_running == 1
    assert s.waiting_on == {"kind": "subagents_running", "detail": "1"}
    assert s.derive_status(datetime.now()) == WORKING


def test_gather_sessions_sets_repos_and_waiting_on(tmp_path):
    sessions_dir = tmp_path / "sessions"
    projects_dir = tmp_path / "projects"
    pid = os.getpid()
    _write_registry_entry(sessions_dir, "s1", pid, cwd=f"{REPOS}/jeeves")

    slug_dir = projects_dir / "-Users-me-jeeves"
    slug_dir.mkdir(parents=True)
    records = [
        {
            "type": "assistant",
            "timestamp": "2026-09-18T09:00:00Z",
            "cwd": f"{REPOS}/jeeves",
            "message": {
                "content": [
                    {
                        "type": "tool_use", "id": "tu1", "name": "AskUserQuestion",
                        "input": {"questions": [{"question": "Which one?"}]},
                    },
                ],
                "stop_reason": "tool_use",
            },
        },
    ]
    (slug_dir / "s1.jsonl").write_text("\n".join(_line(r) for r in records) + "\n")

    lister = _FakeLister({})
    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        lister,
        sessions_dir=sessions_dir,
        projects_dir=projects_dir,
        status_snapshots={},
        pid_by_tty=lambda: {},
        cwd_by_pids=lambda pids: {},
    )

    assert len(sessions) == 1
    s = sessions[0]
    assert s.repos_touched == ["jeeves"]
    assert s.repos_edited == []
    assert s.waiting_on == {"kind": "ask_user_question", "detail": "Which one?"}
    assert s.turn_ended is False


def test_compute_waiting_on_prompt_from_registry_waiting_status():
    # An open AskUserQuestion or permission dialog is not in the transcript
    # until answered: the transcript ends at a resolved tool result.
    transcript = {
        "newest_assistant": {
            "stop_reason": "tool_use",
            "text": "",
            "tool_uses": [{"id": "tu1", "name": "Bash", "input": {"command": "ls"}}],
        },
        "resolved_tool_use_ids": {"tu1"},
    }
    assert compute_waiting_on(transcript, "waiting", 0.5, 1) == {
        "kind": "prompt",
        "detail": "a question or permission dialog is open (not in the transcript yet)",
    }
    assert compute_waiting_on(transcript, "idle", 0.5, 1) == {"kind": "subagents_running", "detail": "1"}


def test_interrupted_turn_counts_as_ended(tmp_path):
    path = tmp_path / "s.jsonl"
    records = [
        {"type": "user", "timestamp": "2026-09-18T09:14:40.000Z", "message": {"role": "user", "content": "do it"}},
        {"type": "assistant", "timestamp": "2026-09-18T09:14:52.000Z",
         "message": {"role": "assistant", "stop_reason": None,
                     "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "timestamp": "2026-09-18T09:14:54.000Z",
         "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    t = tail_read_transcript(path)
    assert t["last_turn"] == "end_turn"
    assert t["interrupted"] is True
    assert compute_waiting_on(t, "idle", 5.0, 0) == {
        "kind": "interrupted", "detail": "turn interrupted by user, waiting for a new prompt"}


def test_idle_compaction_keeps_the_finished_turn(tmp_path):
    # Claude Code compacts an idle session and writes the summary as a user
    # record (isCompactSummary). No prompt was typed, so the turn is still over.
    path = tmp_path / "s.jsonl"
    records = [
        {"type": "user", "timestamp": "2026-10-24T09:00:00.000Z", "message": {"role": "user", "content": "deploy"}},
        {"type": "assistant", "timestamp": "2026-10-24T09:04:21.693Z",
         "message": {"role": "assistant", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": "Deployed. Test it?"}]}},
        {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-10-24T09:58:59.945Z",
         "content": "Conversation compacted"},
        {"type": "user", "timestamp": "2026-10-24T09:58:59.937Z", "isCompactSummary": True,
         "isVisibleInTranscriptOnly": True,
         "message": {"role": "user", "content": "This session is being continued from a previous conversation "
                                                "that ran out of context. The summary below covers it."}},
        {"type": "system", "subtype": "informational", "timestamp": "2026-10-24T09:59:00.399Z",
         "content": "Compacted while idle, before the prompt cache expired"},
    ]
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    t = tail_read_transcript(path)
    assert t["last_turn"] == "end_turn"
    assert t["last_turn_ts"] == _expected_local("2026-10-24T09:04:21.693Z")
    assert t["user_prompts"] == ["deploy"]
    assert compute_waiting_on(t, "idle", 55.0, 0)["kind"] == "question_text"


def test_tail_read_tracks_background_task_starts_and_ends(tmp_path):
    def result(ts, tool_use_result, content=None):
        return {"type": "user", "timestamp": ts, "toolUseResult": tool_use_result,
                "message": {"content": content or [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}}

    records = [
        result("2026-09-23T09:00:00Z", {"stdout": "", "backgroundTaskId": "bdone"}),
        result("2026-09-23T09:01:00Z", {"stdout": "", "backgroundTaskId": "brun"}),
        result("2026-09-23T09:02:00Z", {"taskId": "bmon", "timeoutMs": 540000, "persistent": False}),
        result("2026-09-23T09:03:00Z", {"stdout": "", "backgroundTaskId": "bstop"}),
        {"type": "user", "timestamp": "2026-09-23T09:04:00Z",
         "message": {"content": "<task-notification>\n<task-id>bdone</task-id>\n<status>completed</status>\n</task-notification>"}},
        result("2026-09-23T09:05:00Z", {"message": "Successfully stopped task: bstop", "task_id": "bstop"}),
        result("2026-09-23T09:06:00Z", {"stdout": "", "backgroundTaskId": "bqueued"}),
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-09-23T09:07:00Z",
         "content": "<task-notification>\n<task-id>bqueued</task-id>\n<status>completed</status>\n</task-notification>"},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    tasks = tail_read_transcript(path, tail_bytes=1024 * 1024)["background_tasks"]

    assert {k: v["ended"] for k, v in tasks.items()} == {"bdone": True, "brun": False, "bmon": False, "bstop": True, "bqueued": True}
    assert tasks["bmon"]["timeout_ms"] == 540000
    assert tasks["brun"]["ts"] == _expected_local("2026-09-23T09:01:00Z")


def test_monitor_event_notice_does_not_end_the_monitor(tmp_path):
    # clavesa-identity, 2026-12-13: every Monitor event line carries the
    # monitor's task-id; reading it as a completion made the session look
    # finished while a shell and a Monitor still ran.
    def notice(task_id, summary, ts):
        return {"type": "queue-operation", "operation": "enqueue", "timestamp": ts,
                "content": f"<task-notification>\n<task-id>{task_id}</task-id>\n<summary>{summary}</summary>\n"
                           "<event>11:39:22  test: green</event>\n</task-notification>"}

    records = [
        {"type": "user", "timestamp": "2026-12-13T11:35:06Z", "toolUseResult": {"taskId": "bmon", "timeoutMs": 10800000},
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}},
        {"type": "user", "timestamp": "2026-12-13T11:35:07Z", "toolUseResult": {"stdout": "", "backgroundTaskId": "bsh"},
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}},
        notice("bmon", 'Monitor event: \\"release gates\\"', "2026-12-13T11:39:22Z"),
        notice("bmon", "Monitor event: gates", "2026-12-13T11:50:44Z"),
        notice("bsh", 'Background command \\"make\\" completed', "2026-12-13T11:51:00Z"),
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")
    tasks = tail_read_transcript(path, tail_bytes=1024 * 1024)["background_tasks"]
    assert {k: v["ended"] for k, v in tasks.items()} == {"bmon": False, "bsh": True}


def test_headless_claude_runs_are_not_sessions(tmp_path, monkeypatch):
    import json
    from podbay import sources
    monkeypatch.setattr(sources, "_pid_alive", lambda pid: True)
    for pid, entrypoint in ((1, "cli"), (2, "sdk-cli")):
        (tmp_path / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": str(pid), "entrypoint": entrypoint}))
    assert [e["pid"] for e in sources.read_registry(tmp_path)] == [1]


def test_tail_read_parallel_tool_calls_stamped_end_turn_are_not_a_finish(tmp_path):
    """Claude Code stamps end_turn on every record of a message that also
    holds tool_use blocks. The session is working, not finished."""
    records = [
        {"type": "user", "timestamp": "2026-10-06T15:15:50Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "t0"}]}},
        {"type": "assistant", "timestamp": "2026-10-06T15:15:51Z",
         "message": {"id": "m1", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Research next."}]}},
        {"type": "assistant", "timestamp": "2026-10-06T15:15:52Z",
         "message": {"id": "m1", "stop_reason": "end_turn", "content": [{"type": "tool_use", "id": "t1", "name": "WebSearch", "input": {}}]}},
        {"type": "assistant", "timestamp": "2026-10-06T15:15:53Z",
         "message": {"id": "m1", "stop_reason": "end_turn", "content": [{"type": "tool_use", "id": "t2", "name": "WebSearch", "input": {}}]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    result = tail_read_transcript(path)

    assert result["last_turn"] == "in_progress"
    assert result["newest_assistant"]["stop_reason"] == "tool_use"


def test_tail_read_text_only_end_turn_after_a_tool_message_still_finishes(tmp_path):
    records = [
        {"type": "assistant", "timestamp": "2026-10-06T15:15:52Z",
         "message": {"id": "m1", "stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}},
        {"type": "user", "timestamp": "2026-10-06T15:15:53Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
        {"type": "assistant", "timestamp": "2026-10-06T15:15:54Z",
         "message": {"id": "m2", "stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(_line(r) for r in records) + "\n")

    assert tail_read_transcript(path)["last_turn"] == "end_turn"


def _agent_record(kind: str) -> dict:
    """The newest record of a subagent's own transcript: a tool call still
    running, or the hand-back that ends its turn."""
    if kind == "tool_call":
        return {"type": "assistant", "timestamp": "2026-10-08T18:50:14.622Z", "isSidechain": True,
                "message": {"content": [{"type": "tool_use", "id": "tu5", "name": "Bash", "input": {}}], "stop_reason": None}}
    return {"type": "user", "timestamp": "2026-10-08T17:13:22.755Z", "isSidechain": True, "toolEndsTurn": True,
            "message": {"content": [{"type": "tool_result", "tool_use_id": "tu6", "content": "Report delivered to your caller."}]}}


def test_count_running_subagents_counts_a_quiet_agent_whose_launch_left_the_tail(tmp_path):
    # raide-build-3d-2, 2026-10-08: the step 5 agent's launch was 800 KB
    # back, past the 512 KB tail, after two pasted screenshots. Inside a
    # long tool call its file was older than the main turn's end, so the
    # count read 0 and the session read as finished between its writes.
    sub_dir = tmp_path / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    now = datetime.now()
    quiet = (now - timedelta(minutes=3)).timestamp()
    running = sub_dir / "agent-a9032d534ed42d37f.jsonl"
    running.write_text(_line(_agent_record("handback")) + "\n" + _line(_agent_record("tool_call")) + "\n")
    finished = sub_dir / "agent-aebaad53184610534.jsonl"
    finished.write_text(_line(_agent_record("tool_call")) + "\n" + _line(_agent_record("handback")) + "\n")
    for path in (running, finished):
        os.utime(path, (quiet, quiet))
    main_turn_ended = now - timedelta(minutes=1)
    started = now - timedelta(hours=1)

    assert count_running_subagents(tmp_path, "s1", main_turn_ended, now=now, started_at=started) == 1
    # its notification in the tail: done, whatever its file says
    assert count_running_subagents(tmp_path, "s1", main_turn_ended, now=now, started_at=started,
                                   notified_agents={"a9032d534ed42d37f"}) == 0
    # written before this claude started (a restart kills its agents) or too long ago
    assert count_running_subagents(tmp_path, "s1", main_turn_ended, now=now, started_at=now - timedelta(minutes=2)) == 0
    assert count_running_subagents(tmp_path, "s1", main_turn_ended, now=now + timedelta(hours=7), started_at=started) == 0


def test_tail_read_notes_notified_agents(tmp_path):
    path = tmp_path / "s1.jsonl"
    launched = datetime.now() - timedelta(minutes=5)
    path.write_text("\n".join(_line(r) for r in _launch_records("a7fa564ac2aac1a82", launched, notified=True)) + "\n")
    assert tail_read_transcript(path)["notified_agents"] == {"a7fa564ac2aac1a82"}


def test_a_live_session_on_a_removed_label_is_listed_and_its_terminal_is_not_free(monkeypatch, tmp_path):
    """2026-12-14 06:50: Head Jeeves ran on the removed personal dir in #2.
    Inventory left it out and offered #2 as free, so `podbay open` could
    type a new session into it. A live claude always counts as a session."""
    from datetime import datetime

    from podbay import accounts as accounts_mod, inventory, opened as opened_mod, sources as sources_mod

    home = tmp_path / "home"
    (home / ".claude" / "sessions").mkdir(parents=True)
    pid = os.getpid()  # a pid _pid_alive will consider live
    _write_registry_entry(home / ".claude-personal" / "sessions", "hj-personal", pid)
    monkeypatch.setattr(sources_mod, "removed_accounts", lambda home=None, _h=home: accounts_mod.removed_accounts(_h))
    tty = "/dev/ttys002"
    opened_mod.record(tty, "head-jeeves", None, datetime.now())  # podbay open started this terminal
    tab = TabInfo(tty=tty, tab_id="t2", title="head-jeeves")

    sessions = gather_sessions(
        StateStore(tmp_path / "state.json"),
        _FakeLister({tty: tab}, tabs_by_pid={pid: tab}),
        status_snapshots={},
        pid_by_tty=lambda: {tty: pid},
        cwd_by_pids=lambda pids: {},
        accounts=accounts_mod.discover(home),
    )
    payload = inventory.inventory_payload(sessions, exclude=set())

    assert [(s["session_id"], s["account"], s["account_removed"]) for s in payload["sessions"]] == [("hj-personal", "personal", True)]
    assert payload["free_terminals"] == []
    assert "personal (removed)" in inventory.render_table(payload)
    # Still no account: podbay never offers or runs anything as it.
    assert [a.label for a in accounts_mod.discover(home)] == ["claude"]


def test_a_background_launch_far_before_the_tail_window_still_counts(tmp_path):
    # clavesa-bot-filter, 2026-12-16: the launch was 680 KB before the end of
    # the transcript, outside the 512 KB tail, so the session read as idle.
    from podbay.sources import scan_background_tasks

    def rec(ts, **kw):
        return {"type": "user", "timestamp": ts, "toolUseResult": kw, "message": {"content": "x"}}

    path = tmp_path / "long.jsonl"
    lines = [_line(rec("2026-12-16T15:56:28Z", backgroundTaskId="bgate")),
             _line(rec("2026-12-16T15:57:00Z", backgroundTaskId="bdone"))]
    lines.append(_line({"type": "queue-operation", "timestamp": "2026-12-16T16:00:00Z",
                        "content": "<task-notification>\n<task-id>bdone</task-id>\n</task-notification>"}))
    lines += [_line({"type": "api-request-blob", "blob": "y" * 4000}) for _ in range(300)]  # over 1 MB
    lines.append(_line({"type": "user", "timestamp": "2026-12-16T16:30:00Z", "message": {"content": "hello"}}))
    path.write_text("\n".join(lines) + "\n")

    assert "bgate" not in tail_read_transcript(path, tail_bytes=64 * 1024)["background_tasks"]
    tasks = scan_background_tasks(path)
    assert {k: v["ended"] for k, v in tasks.items()} == {"bgate": False, "bdone": True}

    with path.open("a") as fh:  # only the appended bytes are read next time, and an end is seen
        fh.write(_line({"type": "queue-operation", "timestamp": "2026-12-16T17:00:00Z",
                        "content": "<task-notification>\n<task-id>bgate</task-id>\n</task-notification>"}) + "\n")
    assert scan_background_tasks(path)["bgate"]["ended"] is True


def test_a_phone_message_to_head_jeeves_is_kept_as_typed(tmp_path):
    # Claude Code stores /head-jeeves phone ... wrapped in command tags; the
    # heat check on his own thread needs the text inside it.
    from podbay.mood import head_jeeves_user_prompts
    path = tmp_path / "hj.jsonl"
    phone = ("<command-message>head-jeeves</command-message>\n<command-name>/head-jeeves</command-name>\n"
             "<command-args>phone 0001 head-jeeves: ffs stop guessing</command-args>")
    other = "<command-message>compact</command-message>\n<command-name>/compact</command-name>\n<command-args>x</command-args>"
    records = [
        {"type": "user", "timestamp": "2026-12-18T09:00:00.000Z", "message": {"role": "user", "content": phone}},
        {"type": "user", "timestamp": "2026-12-18T09:01:00.000Z", "message": {"role": "user", "content": other}},
        {"type": "user", "timestamp": "2026-12-18T09:02:00.000Z",
         "message": {"role": "user", "content": "podbay event a: a has finished."}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    t = tail_read_transcript(path)
    assert t["user_prompts"] == ["/head-jeeves phone 0001 head-jeeves: ffs stop guessing", "podbay event a: a has finished."]
    assert head_jeeves_user_prompts(t["user_prompts"]) == ["ffs stop guessing"]
