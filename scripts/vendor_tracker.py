#!/usr/bin/env python3
"""The vendored clavesa tracker: site/tracker.js and mobile/app/tracker.js are
web-tracker/tracker.js of a public clavesa release tag, byte for byte.

    vendor_tracker.py               check both copies against the pin
                                    (analytics/tracker.pin), offline; make deploy
                                    and make mobile-deploy run it first
    vendor_tracker.py --tag         also check the pin against the public tag
                                    (make tracker-check)
    vendor_tracker.py --pin VERSION copy the tag's tracker into both places
                                    and pin it (make tracker-pin VERSION=v2.34.2)

A hand edit of either copy fails the check, so neither copy can drift from
the release it names. tests/test_tracker_pin.py runs the offline check. After
a new pin, run python3 scripts/stamp_sw.py: the app shell changed.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from vendor_clavesa_bots import tag_files

REPO = Path(__file__).resolve().parent.parent
PIN = REPO / "analytics" / "tracker.pin"
SOURCE = "web-tracker/tracker.js"
COPIES = ("site/tracker.js", "mobile/app/tracker.js")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check(pin: dict) -> None:
    bad = [c for c in COPIES if digest((REPO / c).read_bytes()) != pin["sha256"]]
    if bad:
        sys.exit(f"{', '.join(bad)}: not clavesa {pin['version']}'s {SOURCE} ({PIN.relative_to(REPO)}). "
                 "Change the tracker in clavesa and release it, then make tracker-pin VERSION=<tag>")


def main(argv: list[str]) -> None:
    if len(argv) == 2 and argv[0] == "--pin":
        version = argv[1]
        data = tag_files(version, (SOURCE,))[SOURCE]
        for c in COPIES:
            (REPO / c).write_bytes(data)
        PIN.write_text(json.dumps({"version": version, "source": SOURCE, "sha256": digest(data),
                                   "copies": list(COPIES)}, indent=2) + "\n")
        print(f"pinned the tracker of clavesa {version}; now run python3 scripts/stamp_sw.py")
        return
    if argv not in ([], ["--tag"]):
        sys.exit(__doc__)
    pin = json.loads(PIN.read_text())
    check(pin)
    if argv == ["--tag"]:
        if digest(tag_files(pin["version"], (SOURCE,))[SOURCE]) != pin["sha256"]:
            sys.exit(f"{PIN.relative_to(REPO)} is not clavesa {pin['version']}'s {SOURCE} on the public tag")
        print(f"tracker: both copies are clavesa {pin['version']}'s public {SOURCE}")


if __name__ == "__main__":
    main(sys.argv[1:])
