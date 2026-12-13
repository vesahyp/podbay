"""bin/podbay starts the screen again when it ends by a signal or a crash,
over a stand-in `uv` that plays the screen's exits from a list."""

import os
import subprocess
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parent.parent / "bin" / "podbay"

FAKE_UV = """#!/bin/bash
# uv run --project DIR podbay ARGS...: ARGS becomes $@
shift 4
dir="$(dirname "$0")"
case "$1" in
  config) cat "$dir/head-jeeves"; exit 0 ;;
  notify) echo "$2" >> "$dir/pushes"; exit 0 ;;
esac
echo "screen $PODBAY_NO_SPLASH" >> "$dir/runs"
code=$(head -1 "$dir/exits"); sed -i '' 1d "$dir/exits"
exit "$code"
"""


def run(tmp_path, exits, head_jeeves="on"):
    (tmp_path / "uv").write_text(FAKE_UV)
    (tmp_path / "uv").chmod(0o755)
    (tmp_path / "exits").write_text("".join(f"{e}\n" for e in exits))
    (tmp_path / "head-jeeves").write_text(head_jeeves + "\n")
    env = {**os.environ, "PATH": f"{tmp_path}:/usr/bin:/bin", "PODBAY_RESTART_DELAY": "0"}
    env.pop("PODBAY_NO_SPLASH", None)
    # Popen: conftest replaces subprocess.run with "binary not found".
    with subprocess.Popen(["bash", str(LAUNCHER)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as done:
        done.wait(timeout=30)
    runs = (tmp_path / "runs").read_text().splitlines()
    pushes_file = tmp_path / "pushes"
    pushes = pushes_file.read_text().splitlines() if pushes_file.exists() else []
    return done.returncode, runs, pushes


def test_a_killed_screen_starts_again_without_the_splash_and_pushes(tmp_path):
    code, runs, pushes = run(tmp_path, [143, 0])
    assert code == 0
    assert runs == ["screen ", "screen 1"]
    assert pushes == ["podbay ended (exit 143) and started again by itself. Head Jeeves starts with it if he went down too."]


def test_a_quit_stays_a_quit(tmp_path):
    code, runs, pushes = run(tmp_path, [0])
    assert (code, runs, pushes) == (0, ["screen "], [])


def test_head_jeeves_off_ends_as_before(tmp_path):
    code, runs, pushes = run(tmp_path, [143], head_jeeves="off")
    assert (code, runs, pushes) == (143, ["screen "], [])


def test_three_quick_ends_stop_the_loop(tmp_path):
    code, runs, pushes = run(tmp_path, [1, 1, 1, 0])
    assert code == 1
    assert len(runs) == 3
    assert pushes[-1].startswith("podbay ended three times within a minute")
