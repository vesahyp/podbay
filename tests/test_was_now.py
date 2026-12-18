"""Decision and shipped lines say what changed: `was` and `now`. An entry
without both stays off the board and Head Jeeves hears of it once."""

from datetime import datetime
from types import SimpleNamespace

from podbay import board, boardview
from podbay.app import PodbayApp

NOW = datetime(2026, 12, 18, 9, 0)
FULL = {"kind": "shipped", "repo": "sora", "at": "2026-12-18T08:00", "text": "Lap counter fixed",
        "was": "The lap counter stayed at 1.", "now": "It counts every lap."}


def test_an_entry_without_was_or_now_is_off_the_board():
    headlines = {
        "a": dict(FULL),
        "b": {k: v for k, v in FULL.items() if k != "now"},
        "decision:c": {"kind": "decision", "text": "Ship it?", "was": " ", "now": "x"},
        "decision:d": {"kind": "decision", "text": "Ship it?", "was": "Old.", "now": "New."},
        "p": {"kind": "progress", "text": "Building"},
    }
    found = board.collect({"sessions": []}, NOW, headlines)
    assert [i["id"] for i in found["shipped"]] == ["shipped:a"]
    assert found["shipped"][0]["was"] == "The lap counter stayed at 1." and found["shipped"][0]["now"] == "It counts every lap."
    assert [i["id"] for i in found["decision"]] == ["decision:d"]
    assert [line["key"] for line in board.incomplete_lines(headlines)] == ["b", "decision:c"]


def test_a_live_session_with_an_incomplete_line_shows_nothing_of_it():
    session = {"session_id": "s1", "short_id": "s1", "name": "x", "state": "needs_you", "has_transcript": True,
               "age_seconds": 10, "last_text": "Done."}
    found = board.collect({"sessions": [session]}, NOW, {"s1": {"kind": "shipped", "text": "Live"}})
    assert all(i["id"] != "s1" for items in found.values() for i in items)


def test_a_tested_entry_is_not_reported():
    assert board.incomplete_lines({"a": {"kind": "shipped", "text": "x", "tested": "2026-12-18T09:00"}}) == []


def test_the_board_screen_shows_was_and_now():
    from rich.text import Text
    t = Text()
    boardview._board(t, {"shipped": [{"project": "sora", "target": "sora", "text": "Lap counter fixed",
                                      "was": "It stayed at 1.", "now": "It counts."}]})
    assert "Was: It stayed at 1." in t.plain and "Now: It counts." in t.plain


def test_head_jeeves_hears_once_per_entry(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(board, "HEADLINES_PATH", tmp_path / "headlines.json")
    monkeypatch.setattr(board, "INCOMPLETE_TOLD_PATH", tmp_path / "told.json")
    (tmp_path / "headlines.json").write_text(json.dumps({"decision:x": {"kind": "decision", "text": "Ship it?"}}))
    sent = []
    fake = SimpleNamespace(_head_jeeves=True, _quitting=False,
                           _send_to_head_jeeves=lambda c: sent.append(c) or True,
                           call_from_thread=lambda fn, *a: fn(*a))
    PodbayApp._tell_incomplete_lines(fake)
    PodbayApp._tell_incomplete_lines(fake)
    assert len(sent) == 1 and sent[0].startswith("/head-jeeves event decision:x: The decision line")
    assert "no was or now" in sent[0]
    (tmp_path / "headlines.json").write_text("{}")  # fixed or deleted: forgotten
    PodbayApp._tell_incomplete_lines(fake)
    assert board.load_incomplete_told() == set()
