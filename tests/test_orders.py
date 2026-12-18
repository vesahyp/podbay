"""Open orders: each order of the user's is an order:<slug> entry in
headlines.json, off the board, until Head Jeeves deletes it after its check
passed. One open over a day reaches him once as an event."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from podbay import board
from podbay.app import PodbayApp

NOW = datetime(2026, 12, 18, 9, 0)
ORDER = {"kind": "order", "text": "Tests use the local Claude CLI", "check": "make e2e spends zero Bedrock calls",
         "at": (NOW - timedelta(hours=30)).isoformat()}


def test_an_order_is_never_on_the_board_and_raises_no_stale_line():
    headlines = {"order:local-claude": dict(ORDER), "queue:x": {"kind": "queued", "repo": "sora", "text": "do x"}}
    found = board.collect({"sessions": []}, NOW, headlines)
    assert all(items == [] for items in found.values())
    assert board.stale_lines(found, {"sessions": []}, headlines) == []


def test_an_order_open_over_a_day_is_told_once():
    due, told = board.overdue_orders({"order:local-claude": dict(ORDER)}, {}, NOW)
    assert [(o["key"], o["hours"], o["check"]) for o in due] == [("order:local-claude", 30, "make e2e spends zero Bedrock calls")]
    told["order:local-claude"]["told"] = True
    assert board.overdue_orders({"order:local-claude": dict(ORDER)}, told, NOW + timedelta(hours=5))[0] == []


def test_a_young_order_waits_and_an_order_without_a_time_counts_from_first_seen():
    young = dict(ORDER, at=(NOW - timedelta(hours=2)).isoformat())
    assert board.overdue_orders({"order:a": young}, {}, NOW)[0] == []
    no_time = {k: v for k, v in ORDER.items() if k != "at"}
    due, told = board.overdue_orders({"order:b": no_time}, {}, NOW)
    assert due == [] and told["order:b"]["seen"] == NOW.isoformat(timespec="seconds")
    assert [o["key"] for o in board.overdue_orders({"order:b": no_time}, told, NOW + timedelta(hours=25))[0]] == ["order:b"]


def test_a_deleted_order_drops_out_of_told():
    _, told = board.overdue_orders({"order:a": dict(ORDER)}, {}, NOW)
    assert board.overdue_orders({}, told, NOW)[1] == {}


def test_the_screen_sends_one_event_and_retries_a_failed_send(tmp_path, monkeypatch):
    monkeypatch.setattr(board, "HEADLINES_PATH", tmp_path / "headlines.json")
    monkeypatch.setattr(board, "ORDERS_TOLD_PATH", tmp_path / "orders-told.json")
    import json
    (tmp_path / "headlines.json").write_text(json.dumps({"order:local-claude": ORDER}))
    sent: list[str] = []
    deliver = [False]
    fake = SimpleNamespace(_head_jeeves=True, _quitting=False, _head_jeeves_up=lambda: True,
                           _send_to_head_jeeves=lambda command: sent.append(command) or deliver[0],
                           call_from_thread=lambda fn, *args: fn(*args))
    PodbayApp._tell_overdue_orders(fake)  # his tab is gone: not recorded as told
    deliver[0] = True
    PodbayApp._tell_overdue_orders(fake)
    PodbayApp._tell_overdue_orders(fake)
    assert len(sent) == 2
    assert sent[1].startswith("/head-jeeves event order:local-claude: The order order:local-claude has been open for")
    assert "Its check: make e2e spends zero Bedrock calls" in sent[1]
