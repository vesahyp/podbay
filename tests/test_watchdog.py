import json
from datetime import datetime, timedelta

import pytest

from podbay import config, selfupdate, watchdog

NOW = datetime(2026, 12, 13, 2, 30, 0)


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "head_jeeves_on", lambda path=None: True)
    log = tmp_path / "podbay.log"
    log.write_text(
        "2026-12-13 02:22:29,420 INFO podbay.app: start pid=35459 argv=['send', 'x', 'y']\n"
        "2026-12-13 02:28:37,903 INFO podbay.app: exit signal=SIGTERM\n"
    )
    return {"state_path": tmp_path / "watchdog.json", "screen_path": tmp_path / "screen.json", "log_path": log}


def run(paths, now=NOW, up=False, start_ok=True):
    calls = {"start": 0, "sent": []}

    def start():
        calls["start"] += 1
        return start_ok

    result = watchdog.check(
        now=now, running=lambda: up, start=start,
        send=lambda text: calls["sent"].append(text), **paths,
    )
    return result, calls


def test_starts_the_screen_and_pushes_the_exit_reason(paths):
    result, calls = run(paths)
    assert result == "started"
    assert calls["start"] == 1
    assert calls["sent"] == ["podbay was not running: it ended at 02:28 (signal=SIGTERM). The watchdog started it again, and Head Jeeves starts with it."]


def test_a_running_screen_is_left_alone_and_ends_the_down_period(paths):
    run(paths)
    result, calls = run(paths, now=NOW + timedelta(minutes=1), up=True)
    assert result == "running"
    assert calls["start"] == 0
    assert json.loads(paths["state_path"].read_text()) == {}


def test_waits_between_starts_and_pushes_once_per_down_period(paths):
    run(paths)
    result, calls = run(paths, now=NOW + timedelta(minutes=2))
    assert result == "waiting" and calls["start"] == 0
    result, calls = run(paths, now=NOW + timedelta(minutes=6))
    assert result == "started" and calls["start"] == 1
    assert calls["sent"] == []


def test_a_quit_in_the_screen_stays_down(paths):
    paths["screen_path"].write_text(json.dumps({"pid": 1, "started_at": "x"}))
    selfupdate.record_quit(paths["screen_path"])
    result, calls = run(paths)
    assert result == "quit" and calls["start"] == 0


def test_head_jeeves_off_does_nothing(paths, monkeypatch):
    monkeypatch.setattr(config, "head_jeeves_on", lambda path=None: False)
    result, calls = run(paths)
    assert result == "off" and calls["start"] == 0


def test_a_failed_ps_starts_nothing(paths):
    result, calls = run(paths, up=None)
    assert result == "unknown" and calls["start"] == 0


def test_a_failed_start_says_so(paths):
    result, calls = run(paths, start_ok=False)
    assert result == "failed"
    assert "could not open an iTerm2 window" in calls["sent"][0]


def test_screen_commands_are_recognised():
    from podbay import sources

    assert sources._is_screen_command("/opt/homebrew/bin/uv run --project /Users/x/podbay/.release podbay")
    assert sources._is_screen_command("/Users/x/podbay/.release/.venv/bin/python /Users/x/podbay/.release/.venv/bin/podbay --no-splash")
    assert not sources._is_screen_command("/Users/x/podbay/.release/.venv/bin/python /Users/x/podbay/.release/.venv/bin/podbay watchdog")
