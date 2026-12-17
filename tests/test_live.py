"""The live counter (analytics/live/handler.py): one log file to day sets."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LIVE = REPO / "analytics" / "live" / "handler.py"


VENDOR = REPO / "scripts" / "vendor_clavesa_bots.py"
PIN = REPO / "analytics" / "live" / "clavesa_bots.pin"
RUNNER = REPO / "analytics" / "clavesa" / "runner"


@pytest.fixture(scope="module", autouse=True)
def vendored(tmp_path_factory):
    """The Lambda's clavesa_bots, vendored the way make live-build does. On a
    clone that never ran a pipeline there is no runner, so the files come from
    the pinned public release tag instead (both paths check the pin)."""
    dest = tmp_path_factory.mktemp("lambda")
    args = [str(dest)] if (RUNNER / "clavesa_bots.py").is_file() else ["--release", str(dest)]
    done = subprocess.run([sys.executable, str(VENDOR), *args], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.skip(f"clavesa_bots not available: {done.stderr.strip()}")
    sys.path.insert(0, str(dest))
    yield dest
    sys.path.remove(str(dest))
    sys.modules.pop("clavesa_bots", None)


def test_vendored_copy_is_the_pinned_clavesa_version(vendored):
    """Only the pin test needs the runner: it is what the Lambda zip is built from."""
    if not (RUNNER / "clavesa_bots.py").is_file():
        pytest.skip("no runner yet: run make analytics")
    import hashlib

    pin = json.loads(PIN.read_text())
    for name, want in pin["files"].items():
        assert hashlib.sha256((vendored / name).read_bytes()).hexdigest() == want, f"{name} is not clavesa {pin['version']}'s"


def _load():
    spec = importlib.util.spec_from_file_location("live_handler", LIVE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_handler"] = mod
    spec.loader.exec_module(mod)
    return mod


FIELDS = "#Fields: date time x-edge-location sc-bytes c-ip cs-method cs(Host) cs-uri-stem sc-status cs(Referer) cs(User-Agent) cs-uri-query cs(Cookie) x-edge-result-type\n"
UA = "Mozilla/5.0%20(Macintosh;%20Intel%20Mac%20OS%20X%2010_15_7)%20AppleWebKit/537.36"
BOT = "Mozilla/5.0%20(compatible;%20Googlebot/2.1)"
HEADLESS = "Mozilla/5.0%20HeadlessChrome/120"


def _line(time, ua, query, stem="/t.gif", date="2026-10-18", ip="10.0.0.1"):
    return f"{date}\t{time}\tARN1-C1\t400\t{ip}\tGET\tpodbay.tienoo.com\t{stem}\t200\t-\t{ua}\t{query}\t-\tMiss\n"


def _q(e, sid, t, **extra):
    # The tracker encodes each value and CloudFront encodes the whole field
    # again: a double-encoded query, as in the real log.
    from urllib.parse import quote, urlencode

    return quote(urlencode({"e": e, "uid": "u1", "sid": sid, "p": "/", "t": str(t), **extra}), safe="=&")


def test_counts_people_by_session_and_helsinki_day():
    mod = _load()
    noon = 1792317600000  # 2026-10-18 10:00:00 UTC, 13:00 Helsinki
    late = 1792362000000  # 2026-10-18 22:20:00 UTC, 01:20 on the 19th Helsinki
    lines = [
        "#Version: 1.0\n",
        FIELDS,
        _line("10:00:00", UA, _q("pageview", "s1", noon)),
        _line("10:00:05", UA, _q("click", "s1", noon + 5000, sel="install-copy")),
        _line("10:00:06", UA, _q("click", "s1", noon + 6000, sel="hero-github")),
        _line("10:00:07", UA, _q("click", "s1", noon + 7000, sel="install-copy")),
        _line("10:01:00", UA, _q("pageview", "s2", noon + 60000)),
        _line("10:01:30", UA, _q("click", "s2", noon + 90000, sel="section-hero")),
        _line("10:02:00", BOT, _q("pageview", "s3", noon + 120000)),
        _line("10:02:00", HEADLESS, _q("pageview", "s4", noon + 120000)),
        _line("10:03:00", BOT, "-", stem="/"),
        _line("10:04:00", UA, "-", stem="/index.html"),
        _line("22:20:00", UA, _q("pageview", "s5", late)),
    ]
    days = mod.count(lines)
    assert sorted(days) == ["2026-10-18", "2026-10-19"]
    d = days["2026-10-18"]
    assert d["visits"] == {"s1", "s2"}
    assert d["copies"] == {"s1"}
    assert d["github"] == {"s1"}
    assert days["2026-10-19"]["visits"] == {"s5"}
    # The hour sets: a visit in the hour of its pageview, Helsinki time; a
    # copy or a GitHub click in its own hour. Bots and non-beacons are not
    # in them either.
    assert d["v13"] == {"s1", "s2"}
    assert d["c13"] == {"s1"}
    assert d["g13"] == {"s1"}
    assert not [k for k in d if k[0] in "vcg" and k[1:].isdigit() and k not in ("v13", "c13", "g13")]
    assert days["2026-10-19"]["v01"] == {"s5"}


def test_a_datacenter_ip_alone_is_no_bot_here():
    """The Lambda keeps clavesa's per-hit rules and leaves the datacenter
    address alone out (v2.34.1): a VPN reader counts, an old Chrome from a
    datacenter does not."""
    mod = _load()
    from clavesa_bots import is_datacenter

    dc = "1.12.0.1"
    assert is_datacenter(dc)
    noon = 1792317600000
    old_chrome = "Mozilla/5.0%20(Windows%20NT%2010.0)%20AppleWebKit/537.36%20Chrome/90.0.4430.93%20Safari/537.36"
    days = mod.count([
        FIELDS,
        _line("10:00:00", UA, _q("pageview", "vpn", noon), ip=dc),
        _line("10:00:01", old_chrome, _q("pageview", "old", noon), ip=dc),
    ])
    assert days["2026-10-18"]["visits"] == {"vpn"}


def test_a_visit_that_crosses_the_hour_counts_once_per_set():
    mod = _load()
    t0 = 1792317540000  # 2026-10-18 09:59:00 UTC, 12:59 Helsinki
    lines = [
        FIELDS,
        _line("09:59:00", UA, _q("pageview", "s1", t0)),
        _line("10:00:30", UA, _q("click", "s1", t0 + 90000, sel="install-copy")),
        _line("10:00:40", UA, _q("pageview", "s1", t0 + 100000)),
    ]
    d = mod.count(lines)["2026-10-18"]
    assert d["visits"] == {"s1"} and d["copies"] == {"s1"}
    assert d["v12"] == {"s1"} and d["v13"] == {"s1"}  # a reload in the next hour is a visit there too
    assert d["c13"] == {"s1"} and "c12" not in d


def test_day_summary_has_24_hour_triples():
    mod = _load()
    item = {"visits": {"a", "b"}, "copies": {"a"}, "files": 3, "v07": {"a"}, "v09": {"b"}, "c09": {"a"}}
    out = mod.day_summary(item)
    assert out["visits"] == 2 and out["copies"] == 1 and out["github"] == 0 and out["files"] == 3
    assert len(out["hours"]) == 24
    assert out["hours"][7] == [1, 0, 0] and out["hours"][9] == [1, 1, 0] and out["hours"][0] == [0, 0, 0]
    assert mod.day_summary({})["hours"] == [[0, 0, 0]] * 24


def test_a_webdriver_session_is_no_visit():
    """wd=1 on session_start (clavesa v2.34.3's tracker) makes the whole
    session a headless browser, as flag_bots(webdriver=) does in the
    nightly: its id goes into the wd set, and day_summary takes it out of
    every count, also when its other beacons came in another file or on
    the other day."""
    mod = _load()
    noon = 1792317600000  # 13:00 Helsinki
    first_file = mod.count([
        FIELDS,
        _line("10:00:00", UA, _q("session_start", "pw", noon, wd="1")),
        _line("10:00:01", UA, _q("pageview", "pw", noon + 1000)),
        _line("10:00:02", UA, _q("pageview", "p1", noon + 2000)),
        _line("10:00:03", UA, _q("session_start", "p1", noon + 3000)),
    ])["2026-10-18"]
    assert first_file["wd"] == {"pw"}
    later_file = mod.count([
        FIELDS,
        _line("10:05:00", UA, _q("click", "pw", noon + 300000, sel="install-copy")),
    ])["2026-10-18"]
    assert "wd" not in later_file and later_file["copies"] == {"pw"}
    # The row holds the union of both files, as DynamoDB's ADD makes it.
    row = {k: first_file.get(k, set()) | later_file.get(k, set()) for k in set(first_file) | set(later_file)}
    out = mod.day_summary(row)
    assert out["visits"] == 1 and out["copies"] == 0
    assert out["hours"][13] == [1, 0, 0]
    # Past midnight: the wd set of the other day is passed in.
    assert mod.day_summary({"visits": {"pw", "p2"}, "v00": {"pw"}}, {"pw"})["visits"] == 1
    assert mod.day_summary({"visits": {"pw", "p2"}, "v00": {"pw"}}, {"pw"})["hours"][0] == [0, 0, 0]


def test_log_clock_is_the_fallback_for_a_bad_beacon_clock():
    mod = _load()
    lines = [FIELDS, _line("22:30:00", UA, _q("pageview", "s9", "nope"))]
    assert list(mod.count(lines)) == ["2026-10-19"]
