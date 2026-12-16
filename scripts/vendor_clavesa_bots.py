#!/usr/bin/env python3
"""Copy clavesa's shared bot classifier into a directory, for the live Lambda.

    vendor_clavesa_bots.py DEST    copy clavesa_bots.py and its ranges file
                                   into DEST (make live-build)
    vendor_clavesa_bots.py --pin   record the installed clavesa version and
                                   the hashes of those files (make live-pin),
                                   after checking them against the public
                                   clavesa release tag of that version
    vendor_clavesa_bots.py --release DEST
                                   copy the pinned version's files from that
                                   public tag (tests on a clone with no
                                   runner)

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
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "analytics" / "clavesa" / "runner"
PIN = REPO / "analytics" / "live" / "clavesa_bots.pin"
FILES = ("clavesa_bots.py", "clavesa_bots_ranges_v4.txt")
# The public clavesa repository: a published release and its tag are what
# was released. A grep of a checkout's history could name a commit that was
# never tagged or published.
CLAVESA_REPO = "vesahyp/clavesa"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runner_hashes() -> dict[str, str]:
    missing = [n for n in FILES if not (RUNNER / n).is_file()]
    if missing:
        sys.exit(f"{', '.join(missing)} not in {RUNNER}: run a pipeline (make analytics) so clavesa writes the runner")
    return {n: digest(RUNNER / n) for n in FILES}


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "podbay-vendor-clavesa-bots"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read()


def tag_files(version: str, paths: tuple[str, ...]) -> dict[str, bytes]:
    """{path: bytes} of files at the public clavesa tag `version` ("v2.34.2"),
    once GitHub says that tag is a published release (not a draft, not a
    prerelease). scripts/vendor_tracker.py uses it too."""
    try:
        rel = json.loads(_get(f"https://api.github.com/repos/{CLAVESA_REPO}/releases/tags/{version}"))
        if rel.get("draft") or rel.get("prerelease"):
            raise ValueError("the release is a draft or a prerelease")
        raw = f"https://raw.githubusercontent.com/{CLAVESA_REPO}/refs/tags/{version}"
        return {path: _get(f"{raw}/{path}") for path in paths}
    except (urllib.error.URLError, ValueError, OSError) as e:
        sys.exit(f"cannot read clavesa {version}'s public release tag in {CLAVESA_REPO}: {e}")


def release_files(version: str) -> dict[str, bytes]:
    """The two runner files as the public tag of `version` has them."""
    got = tag_files(version, tuple(f"internal/runner/files/{n}" for n in FILES))
    return {n: got[f"internal/runner/files/{n}"] for n in FILES}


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
        got = runner_hashes()
        rel = {n: hashlib.sha256(b).hexdigest() for n, b in release_files(version).items()}
        if got != rel:
            sys.exit(f"the runner's clavesa_bots files are not the public release tag's of clavesa {version} "
                     "(a dev build wrote them?): run the pipeline with the released clavesa, then make live-pin")
        PIN.write_text(json.dumps({"version": version, "files": got}, indent=2) + "\n")
        print(f"pinned clavesa {version}")
        return
    if len(argv) == 2 and argv[0] == "--release":
        pin = json.loads(PIN.read_text())
        files = release_files(pin["version"])
        if {n: hashlib.sha256(b).hexdigest() for n, b in files.items()} != pin["files"]:
            sys.exit(f"the release tag's files are not the pin's: {PIN}")
        dest = Path(argv[1])
        dest.mkdir(parents=True, exist_ok=True)
        for n, b in files.items():
            (dest / n).write_bytes(b)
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
