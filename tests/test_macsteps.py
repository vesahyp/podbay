"""Hand steps at the Mac: never pushed, shown once when the Mac is next in use."""

from types import SimpleNamespace

from podbay import board, macsteps, voice
from podbay.app import PodbayApp, cmd_notify

HEADLINES = {
    "decision:gsc-signin": {"kind": "decision", "text": "At the Mac: sign in to Google in the open Chrome window."},
    "decision:mfa": {"kind": "decision", "text": "On the phone: send the MFA code for the admin role."},
    "s-1": {"kind": "progress", "text": "At the Mac: not a decision"},
}


def test_only_mac_decisions_are_pending():
    assert macsteps.pending(HEADLINES) == [("decision:gsc-signin", "At the Mac: sign in to Google in the open Chrome window.")]


def test_shown_once_and_only_while_the_mac_is_in_use():
    steps = macsteps.pending(HEADLINES)
    assert macsteps.to_show(steps, set(), idle=900) == ([], set())  # away: wait
    assert macsteps.to_show(steps, set(), idle=None) == ([], set())  # unknown: wait
    new, shown = macsteps.to_show(steps, set(), idle=3)
    assert [k for k, _ in new] == ["decision:gsc-signin"] and shown == {"decision:gsc-signin"}
    assert macsteps.to_show(steps, shown, idle=3) == ([], shown)  # once
    assert macsteps.to_show([], shown, idle=3) == ([], set())  # answered: forgotten


def test_idle_seconds_reads_hid_idle_time():
    out = SimpleNamespace(stdout='  |   "HIDIdleTime" = 2500000000\n')
    assert macsteps.idle_seconds(run=lambda *a, **k: out) == 2.5
    assert macsteps.idle_seconds(run=lambda *a, **k: SimpleNamespace(stdout="")) is None


def test_the_notification_text_never_enters_the_script():
    calls = []
    macsteps.mac_notification("T", 'x" & do shell script "rm', run=lambda argv, **k: calls.append(argv) or SimpleNamespace(returncode=0))
    assert calls[0][-1] == 'x" & do shell script "rm' and 'rm' not in calls[0][2]


def test_a_mac_step_is_never_pushed(monkeypatch, capsys):
    from podbay import notify
    monkeypatch.setattr(notify, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("pushed")))
    assert cmd_notify("At the Mac: sign in to Google.") == 1
    assert "never pushed" in capsys.readouterr().err


def test_the_screen_shows_the_list_once(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(board, "HEADLINES_PATH", tmp_path / "headlines.json")
    monkeypatch.setattr(macsteps, "SHOWN_PATH", tmp_path / "shown.json")
    monkeypatch.setattr(macsteps, "idle_seconds", lambda: 2.0)
    notes = []
    monkeypatch.setattr(macsteps, "mac_notification", lambda title, text: notes.append(text) or True)
    (tmp_path / "headlines.json").write_text(json.dumps(HEADLINES))
    toasts = []
    fake = SimpleNamespace(_quitting=False, notify=lambda text, **k: toasts.append((text, k["title"])),
                           call_from_thread=lambda fn, *a, **k: fn(*a, **k))
    PodbayApp._show_mac_steps(fake)
    PodbayApp._show_mac_steps(fake)
    assert toasts == [("sign in to Google in the open Chrome window.", voice.MAC_STEPS_TITLE)]
    assert notes == ["sign in to Google in the open Chrome window."]


def test_the_prefix_is_dropped_whatever_its_case():
    assert voice.mac_steps(["at the MAC: sign in", "At the Mac: open Chrome"]) == "sign in · open Chrome"
