#!/usr/bin/env python3
"""Copy clavesa's shared bot classifier into a directory, for the live Lambda.

    vendor_clavesa_bots.py DEST    copy clavesa_bots.py and its ranges file
                                   into DEST (make live-build)
    vendor_clavesa_bots.py --pin   record the installed clavesa version and
                                   the hashes of those files (make live-pin)

The source is the workspace runner (analytics/clavesa/runner/), which clavesa
refreshes from its own binary on a pipeline run. The pin is
analytics/live/clavesa_bots.pin; a copy whose hash is not the pin's is
refused, so the Lambda never ships a classifier other than the one the
pipelines were last pinned to. tests/test_live.py checks the same.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "analytics" / "clavesa" / "runner"
PIN = REPO / "analytics" / "live" / "clavesa_bots.pin"
FILES = ("clavesa_bots.py", "clavesa_bots_ranges_v4.txt")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runner_hashes() -> dict[str, str]:
    missing = [n for n in FILES if not (RUNNER / n).is_file()]
    if missing:
        sys.exit(f"{', '.join(missing)} not in {RUNNER}: run a pipeline (make analytics) so clavesa writes the runner")
    return {n: digest(RUNNER / n) for n in FILES}


def check_against_pin() -> dict:
    pin = json.loads(PIN.read_text())
    got = runner_hashes()
    if got != pin["files"]:
        sys.exit(f"the runner's clavesa_bots files are not clavesa {pin['version']}'s (analytics/live/clavesa_bots.pin): "
                 "after a deliberate clavesa upgrade run make live-pin")
    return pin


def main(argv: list[str]) -> None:
    if argv == ["--pin"]:
        version = subprocess.run(["clavesa", "--version"], capture_output=True, text=True, check=True).stdout.strip()
        PIN.write_text(json.dumps({"version": version, "files": runner_hashes()}, indent=2) + "\n")
        print(f"pinned clavesa {version}")
        return
    if len(argv) != 1:
        sys.exit(__doc__)
    check_against_pin()
    dest = Path(argv[0])
    dest.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy(RUNNER / name, dest / name)


if __name__ == "__main__":
    main(sys.argv[1:])
