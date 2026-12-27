"""The Sites tab's counting (mobile/app/sites.js) over the made-up fixture,
in Node: scripts/sites_check.mjs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_sites_counting_in_node():
    # conftest stubs subprocess.run, so the check starts through Popen.
    with subprocess.Popen(["node", str(ROOT / "scripts" / "sites_check.mjs")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 0, out
