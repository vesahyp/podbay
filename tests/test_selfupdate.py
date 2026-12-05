import subprocess
from types import SimpleNamespace

from podbay import app, selfupdate


def _git(path, *args):
    subprocess.check_call(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args], stdout=subprocess.DEVNULL)


def test_code_version_follows_the_commit(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    first = selfupdate.code_version(tmp_path)
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "two")
    second = selfupdate.code_version(tmp_path)
    assert first and second and first != second
    assert selfupdate.changed(first, second)
    assert not selfupdate.changed(first, first)


def test_unknown_version_never_counts_as_a_change(tmp_path):
    assert selfupdate.code_version(tmp_path) is None
    assert not selfupdate.changed(None, "abc")
    assert not selfupdate.changed("abc", None)


def _screen(version, polls=None):
    exited = []
    return SimpleNamespace(_quitting=False, _polls=polls or {}, _code_version=version, _restart=False, _restart_waiting_since=None, exit=lambda: exited.append(1)), exited


def test_the_screen_restarts_when_the_installed_code_moved(monkeypatch):
    monkeypatch.setattr(selfupdate, "code_version", lambda: "new")
    screen, exited = _screen("old")
    app.PodbayApp._check_code_version(screen)
    assert screen._restart and exited == [1]


def test_the_screen_stays_while_the_code_is_the_same_or_a_poll_runs(monkeypatch):
    monkeypatch.setattr(selfupdate, "code_version", lambda: "new")
    screen, exited = _screen("new")
    app.PodbayApp._check_code_version(screen)
    screen2, exited2 = _screen("old", polls={"usage": 1})
    app.PodbayApp._check_code_version(screen2)
    assert exited == [] and exited2 == [] and not screen2._restart


def test_no_poll_starts_once_the_code_moved_so_the_polls_can_drain(monkeypatch):
    """The scan runs every 3 s and may take most of it: waiting for a moment
    with no poll never ends unless the waiting stops new polls."""
    monkeypatch.setattr(selfupdate, "code_version", lambda: "new")
    screen, exited = _screen("old", polls={"session scan": 1})
    app.PodbayApp._check_code_version(screen)
    assert exited == [] and screen._restart_waiting_since is not None
    screen2 = SimpleNamespace(_quitting=False, _scanning=False, _machine_scanning=False, _usage_scanning=False,
                              _restart_waiting_since=screen._restart_waiting_since)
    app.PodbayApp.trigger_refresh(screen2)
    app.PodbayApp._refresh_machine(screen2)
    app.PodbayApp._refresh_usage(screen2)
    assert not (screen2._scanning or screen2._machine_scanning or screen2._usage_scanning)
    screen._polls.clear()
    app.PodbayApp._check_code_version(screen)
    assert screen._restart and exited == [1]


def test_a_poll_that_never_ends_holds_the_restart_only_for_the_patience(monkeypatch):
    monkeypatch.setattr(selfupdate, "code_version", lambda: "new")
    clock = [1000.0]
    monkeypatch.setattr(app.time, "monotonic", lambda: clock[0])
    screen, exited = _screen("old", polls={"machine": 1})
    app.PodbayApp._check_code_version(screen)
    clock[0] += app.RESTART_PATIENCE_SECONDS - 1
    app.PodbayApp._check_code_version(screen)
    assert exited == []
    clock[0] += 2
    screen._polls["open /x"] = 1
    app.PodbayApp._check_code_version(screen)
    assert exited == []  # an open in flight still holds it
    del screen._polls["open /x"]
    app.PodbayApp._check_code_version(screen)
    assert screen._restart and exited == [1]


def test_release_lag_names_a_push_that_skipped_make_install(tmp_path):
    from podbay import inventory

    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "installed")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the fix")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(tmp_path, "checkout", "-q", "--detach", "HEAD~1")

    lag = selfupdate.release_lag(tmp_path)
    assert lag is not None and lag["behind"] == 1
    assert lag["installed"] != lag["origin_main"]

    line = f"installed podbay is 1 commit behind origin/main (installed {lag['installed']}, origin/main {lag['origin_main']})"
    assert any(line in x for x in inventory.machine_lines({"release": lag}))

    _git(tmp_path, "checkout", "-q", "--detach", "origin/main")
    assert selfupdate.release_lag(tmp_path) is None
    assert not any("behind origin/main" in x for x in inventory.machine_lines({"release": None}))


def test_release_lag_is_unknown_outside_git(tmp_path):
    assert selfupdate.release_lag(tmp_path) is None


def test_a_restart_replaces_the_process_and_leaves_no_parent_behind(tmp_path):
    """The restart must take the running process's place. Starting the new
    screen as a child kept every old one alive, one level per release."""
    import os
    import sys
    import textwrap

    prefix, bindir, out = tmp_path / "venv", tmp_path / "bin", tmp_path / "out"
    (prefix / "bin").mkdir(parents=True)
    bindir.mkdir()
    entry = prefix / "bin" / "podbay"
    entry.write_text(f'#!/bin/sh\necho "new $$ $PPID $*" >> "{out}"\n')
    uv = bindir / "uv"
    uv.write_text(f'#!/bin/sh\necho "uv $*" >> "{out}"\n')
    entry.chmod(0o755)
    uv.chmod(0o755)

    code = textwrap.dedent(f"""
        import os
        from pathlib import Path
        from podbay import selfupdate
        with open({str(out)!r}, "a") as f:
            f.write(f"old {{os.getpid()}} {{os.getppid()}}\\n")
        selfupdate.restart(["list", "--no-splash"], root=Path({str(tmp_path)!r}), prefix={str(prefix)!r})
    """)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    old = subprocess.Popen([sys.executable, "-c", code], env=env)
    assert old.wait(timeout=30) == 0

    lines = out.read_text().splitlines()
    assert lines[0] == f"old {old.pid} {os.getpid()}"
    assert lines[1] == f"uv sync --project {tmp_path} --quiet"
    # the same pid, with this test as its parent: replaced, not nested
    assert lines[2] == f"new {old.pid} {os.getpid()} list --no-splash"


def test_the_screen_records_its_pid_and_commit_and_inventory_reads_it(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    path = tmp_path / "screen.json"
    selfupdate.record_screen(path, repo)
    status = selfupdate.screen_status(path, repo)
    assert status["running"] and status["current"]
    assert status["pid"] == __import__("os").getpid()
    assert status["commit"] == status["installed"] == selfupdate.code_version(repo)[:7]
    _git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    status = selfupdate.screen_status(path, repo)
    assert status["running"] and not status["current"]
    from podbay import inventory
    assert any("restarts itself" in line for line in inventory.machine_lines({"screen": status}))


def test_a_dead_or_missing_screen(tmp_path):
    path = tmp_path / "screen.json"
    assert selfupdate.screen_status(path, tmp_path) is None
    path.write_text('{"pid": 999999, "commit": "abc"}')
    status = selfupdate.screen_status(path, tmp_path)
    assert not status["running"] and not status["current"]
    from podbay import inventory
    assert any("not running" in line for line in inventory.machine_lines({"screen": status}))
