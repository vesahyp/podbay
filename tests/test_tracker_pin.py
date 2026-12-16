"""The vendored tracker copies are the pinned clavesa release's, byte for byte
(scripts/vendor_tracker.py, analytics/tracker.pin)."""

import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PIN = REPO / "analytics" / "tracker.pin"


def test_both_tracker_copies_are_the_pinned_release():
    pin = json.loads(PIN.read_text())
    assert pin["copies"] == ["site/tracker.js", "mobile/app/tracker.js"]
    for copy in pin["copies"]:
        got = hashlib.sha256((REPO / copy).read_bytes()).hexdigest()
        assert got == pin["sha256"], f"{copy} is not clavesa {pin['version']}'s tracker: make tracker-pin"
