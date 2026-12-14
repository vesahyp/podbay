import shlex

from podbay import iterm
from podbay.iterm import busy_from_title, strip_title
from pathlib import Path

REPOS = str(Path.home() / "Repositories")


def test_strip_title_removes_idle_glyph_and_python_suffix():
    assert strip_title("✳ jeeves-83 (python)") == "jeeves-83"


def test_strip_title_removes_spinner_glyph():
    assert strip_title("◐ jeeves-83") == "jeeves-83"


def test_strip_title_no_glyph_passthrough():
    assert strip_title("jeeves-83") == "jeeves-83"
    assert strip_title("✳ Sora graphics research (claude)") == "Sora graphics research"


def test_busy_from_title_idle_glyph_is_not_busy():
    assert busy_from_title("✳ jeeves-83") is False


def test_busy_from_title_spinner_glyphs_are_busy():
    for glyph in "◐◓◑◒◴◷◶◵⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏":
        assert busy_from_title(f"{glyph} jeeves-83") is True


def test_busy_from_title_unknown_glyph_is_none():
    assert busy_from_title("? jeeves-83") is None


def test_busy_from_title_alnum_leading_char_is_none():
    assert busy_from_title("jeeves-83") is None


def test_busy_from_title_empty_string_is_none():
    assert busy_from_title("") is None
    assert busy_from_title("   ") is None


def test_parse_listing_marks_current_tab_selected():
    from podbay.iterm import parse_listing

    out = (
        "CURRENT | /dev/ttys002\n"
        "W | w1 | 0 | 0 | 800 | 600 | 2\n"
        "S | /dev/ttys001 | A | w1 | 1 | /Users/me/jeeves | ✳ one (python)\n"
        "S | /dev/ttys002 | B | w1 | 2 | /Users/me/jeeves | ✳ two (python)\n"
    )
    tabs = parse_listing(out)
    assert tabs["/dev/ttys001"].selected is False
    assert tabs["/dev/ttys002"].selected is True
    assert tabs["/dev/ttys002"].title == "two"


def test_parse_listing_without_current_line():
    from podbay.iterm import parse_listing

    tabs = parse_listing("W | w1 | 0 | 0 | 800 | 600 | 1\nS | /dev/ttys001 | A | w1 | 1 | /Users/me/jeeves | ✳ one (python)\n")
    assert list(tabs) == ["/dev/ttys001"]
    assert tabs["/dev/ttys001"].selected is False


def test_parse_listing_carries_window_id_and_tab_index():
    from podbay.iterm import parse_listing

    out = "W | w1 | 0 | 0 | 800 | 600 | 1\nS | /dev/ttys001 | A | w1 | 3 | /Users/me/jeeves | ✳ one (python)\n"
    tabs = parse_listing(out)
    assert tabs["/dev/ttys001"].window_id == "w1"
    assert tabs["/dev/ttys001"].tab_index == 3


def test_parse_windows_multi_window_multi_tab():
    from podbay.iterm import parse_windows

    out = (
        "W | w1 | 0 | 0 | 800 | 600 | 2\n"
        "S | /dev/ttys001 | A | w1 | 1 | /Users/me/jeeves | ✳ one (python)\n"
        "S | /dev/ttys002 | B | w1 | 2 | /Users/me/jeeves | ✳ two (python)\n"
        "W | w2 | 100 | 100 | 900 | 700 | 1\n"
        "S | /dev/ttys003 | C | w2 | 1 | /Users/me/jeeves | ✳ three (python)\n"
    )
    windows = parse_windows(out)
    assert set(windows) == {"w1", "w2"}
    assert windows["w1"].bounds == (0, 0, 800, 600)
    assert windows["w1"].tab_count == 2
    assert windows["w2"].bounds == (100, 100, 900, 700)
    assert windows["w2"].tab_count == 1


def test_parse_windows_negative_coordinates():
    from podbay.iterm import parse_windows

    out = "W | w1 | -810 | -1410 | 908 | 0 | 1\n"
    windows = parse_windows(out)
    assert windows["w1"].bounds == (-810, -1410, 908, 0)


def test_parse_all_skips_malformed_lines():
    from podbay.iterm import parse_listing, parse_windows

    out = (
        "W | w1 | 0 | 0 | 800 | 600 | 1\n"
        "S | /dev/ttys001 | A | w1 | 1 | /Users/me/jeeves | ✳ one (python)\n"
        "garbage line with no delimiter\n"
        "W | broken | not-a-number | 0 | 800 | 600 | 1\n"
        "S | /dev/ttys002 | onlythree\n"
        "\n"
    )
    tabs = parse_listing(out)
    windows = parse_windows(out)
    assert list(tabs) == ["/dev/ttys001"]
    assert list(windows) == ["w1"]


def test_tabinfo_backward_compatible_constructor():
    from podbay.iterm import TabInfo

    t = TabInfo(tty="/dev/ttys001", tab_id="A", title="one")
    assert t.window_id is None
    assert t.tab_index is None


def test_windowinfo_fields():
    from podbay.iterm import WindowInfo

    w = WindowInfo(window_id="w1", bounds=(-810, -1410, 908, 0), tab_count=3)
    assert w.window_id == "w1"
    assert w.bounds == (-810, -1410, 908, 0)
    assert w.tab_count == 3


class _FakeCompletedProcess:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def test_open_window_returns_new_window_id(monkeypatch):
    import podbay.iterm as iterm

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeCompletedProcess(stdout="98765\n")

    monkeypatch.setattr(iterm.subprocess, "run", fake_run)
    assert iterm.open_window() == "98765"
    # argv-based: command/profile travel as trailing argv items, never
    # interpolated into the script text.
    assert calls[0][-2:] == ["", ""]


def test_open_window_passes_command_and_profile_as_argv(monkeypatch):
    import podbay.iterm as iterm

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeCompletedProcess(stdout="1\n")

    monkeypatch.setattr(iterm.subprocess, "run", fake_run)
    iterm.open_window(command="echo 'hi \" there'", profile="Podbay")
    assert calls[0][-2] == "Podbay"
    assert shlex.split(calls[0][-1])[-1].endswith("{ echo 'hi \" there'; }; exec /bin/zsh -l")
    script = "\n".join(cmd for flag, cmd in zip(calls[0], calls[0][1:]) if flag == "-e")
    assert "create window with profile targetProfile" in script
    # never passed through create window's own `command` param -- that
    # replaces the login shell, so the window would close when it exits
    assert "with command" not in script


def test_open_window_with_tty_splits_on_a_real_tab(monkeypatch):
    import podbay.iterm as iterm

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeCompletedProcess(stdout="17067\t/dev/ttys013\n")

    monkeypatch.setattr(iterm.subprocess, "run", fake_run)
    assert iterm.open_window_with_tty() == ("17067", "/dev/ttys013")
    # a bare `tab` inside the iTerm2 tell block is its tab class, not a
    # tab character: the output read "17067tab/dev/ttys013" and every
    # podbay open into a new window failed
    script = "\n".join(cmd for flag, cmd in zip(calls[0], calls[0][1:]) if flag == "-e")
    assert "& tab &" not in script
    assert "character id 9" in script


def test_open_window_returns_none_on_nonzero_exit(monkeypatch):
    import podbay.iterm as iterm

    monkeypatch.setattr(iterm.subprocess, "run", lambda cmd, **kw: _FakeCompletedProcess(stdout="", returncode=1))
    assert iterm.open_window() is None


def test_open_window_returns_none_when_iterm_unreachable(monkeypatch):
    import podbay.iterm as iterm
    import subprocess as real_subprocess

    def boom(cmd, **kwargs):
        raise real_subprocess.SubprocessError("no iTerm2")

    monkeypatch.setattr(iterm.subprocess, "run", boom)
    assert iterm.open_window() is None


def test_read_session_text_trims_to_last_n_lines(monkeypatch):
    import podbay.iterm as iterm

    calls = []
    lines = [f"line {i}" for i in range(10)]

    def fake_run_applescript(script, timeout=3.0):
        calls.append((script, timeout))
        return "\n".join(lines) + "\n"

    monkeypatch.setattr(iterm, "_run_applescript", fake_run_applescript)
    result = iterm.read_session_text("/dev/ttys005", max_lines=3)
    assert result == "\n".join(lines[-3:])
    assert '"/dev/ttys005"' in calls[0][0]


def test_read_session_text_returns_none_on_no_match(monkeypatch):
    import podbay.iterm as iterm

    monkeypatch.setattr(iterm, "_run_applescript", lambda script, timeout=3.0: "")
    assert iterm.read_session_text("/dev/ttysXYZ") is None


def test_read_session_text_returns_none_when_iterm_unreachable(monkeypatch):
    import podbay.iterm as iterm
    import subprocess as real_subprocess

    def boom(script, timeout=3.0):
        raise real_subprocess.SubprocessError("no iTerm2")

    monkeypatch.setattr(iterm, "_run_applescript", boom)
    assert iterm.read_session_text("/dev/ttys005") is None


def test_itermlister_shares_one_applescript_call_for_tabs_and_windows(monkeypatch):
    import podbay.iterm as iterm

    calls = []

    def fake_run_applescript(script, timeout=3.0):
        calls.append(script)
        return "W | w1 | 0 | 0 | 800 | 600 | 1\nS | /dev/ttys001 | A | w1 | 1 | /Users/me/jeeves | ✳ one (python)\n"

    monkeypatch.setattr(iterm, "_run_applescript", fake_run_applescript)
    lister = iterm.ItermLister()
    tabs = lister.tabs()
    windows = lister.windows()
    assert len(calls) == 1
    assert "/dev/ttys001" in tabs
    assert "w1" in windows


def test_parse_all_keeps_the_session_path():
    from podbay.iterm import parse_listing

    tabs = parse_listing(
        "W | w1 | 0 | 0 | 800 | 600 | 1\n"
        f"S | /dev/ttys001 | A | w1 | 1 | {REPOS}/kafka-infra | ✳ one (python)\n"
        "S | /dev/ttys002 | B | w1 | 2 |  | ✳ two (python)\n"
    )
    assert tabs["/dev/ttys001"].path == f"{REPOS}/kafka-infra"
    assert tabs["/dev/ttys002"].path is None


def test_parse_windows_uses_iterms_own_number_and_ranks_only_as_fallback():
    from podbay.iterm import parse_windows

    # iTerm reused number 2 for a newer window after the old window 2 closed.
    out = (
        "W | 249 | 0 | 0 | 800 | 600 | 1 | 1\n"
        "W | 300 | 0 | 0 | 800 | 600 | 1 | 2\n"
        "W | 280 | 0 | 0 | 800 | 600 | 1 | 3\n"
        "W | 290 | 0 | 0 | 800 | 600 | 1 | \n"
    )
    windows = parse_windows(out)
    assert {w: info.number for w, info in windows.items()} == {"249": 1, "300": 2, "280": 3, "290": 4}


def test_run_applescript_raises_when_the_script_fails(monkeypatch):
    import subprocess as real_subprocess

    import podbay.iterm as iterm

    monkeypatch.setattr(
        iterm.subprocess, "run",
        lambda cmd, **kw: _FakeCompletedProcess(stdout="", returncode=1),
    )
    try:
        iterm._run_applescript(iterm.LIST_SCRIPT)
    except real_subprocess.CalledProcessError:
        return
    raise AssertionError("a failed script must not read as an empty listing")


def test_itermlister_keeps_the_last_listing_when_a_refresh_fails(monkeypatch):
    import subprocess as real_subprocess

    import podbay.iterm as iterm

    answers = [
        "W | w1 | 0 | 0 | 800 | 600 | 1 | 6\nS | /dev/ttys001 | A | w1 | 1 | /Users/me/sora | ✳ Sora graphics research\n",
        None,
    ]

    def fake_run_applescript(script, timeout=3.0):
        out = answers.pop(0)
        if out is None:
            raise real_subprocess.CalledProcessError(1, "osascript", "", "Can't get missing value. (-1728)")
        return out

    monkeypatch.setattr(iterm, "_run_applescript", fake_run_applescript)
    lister = iterm.ItermLister()
    assert lister.tabs()["/dev/ttys001"].title == "Sora graphics research"
    tabs = lister.tabs(force=True)
    assert tabs["/dev/ttys001"].title == "Sora graphics research"
    assert lister.windows()["w1"].number == 6


def test_list_script_skips_a_window_it_cannot_read():
    # The whole listing failed on one window left with no tabs. Each window
    # now builds its lines inside its own try and adds them only at the end.
    from podbay.iterm import LIST_SCRIPT

    body = LIST_SCRIPT[LIST_SCRIPT.index("repeat with w in windows"):]
    assert body.split("\n", 2)[1].strip() == "try"
    assert "set out to out & winOut" in body
    assert "count of tabList" not in body


def _send_argv(cmd):
    """The argv items after the script: the tty, then the text pieces."""
    i = max(k for k, flag in enumerate(cmd) if flag == "-e") + 2
    return cmd[i], cmd[i + 1:]


def test_a_5000_byte_message_arrives_whole_as_one_paste(monkeypatch):
    """Typed terminal input is cut at 1024 bytes (TTYHOG = MAX_CANON): a
    1132-byte report once reached a session as its last 1024 bytes. The
    text now goes in pieces under that, as one bracketed paste."""
    import podbay.iterm as iterm

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeCompletedProcess(stdout="true\n")

    monkeypatch.setattr(iterm.subprocess, "run", fake_run)
    line = "Part %d: \"quoted\", 'ticks', $HOME and ä ö å.\n"
    message = "".join(line % n for n in range(60))
    message += "x" * (5000 - len(message.encode()))
    assert len(message.encode()) == 5000

    assert iterm.send_text("/dev/ttys005", message) is True
    tty, pieces = _send_argv(calls[0])
    assert tty == "/dev/ttys005"
    assert len(pieces) > 1
    assert all(len(p.encode()) <= iterm.PASTE_CHUNK_BYTES for p in pieces)
    joined = "".join(pieces)
    assert joined == iterm.PASTE_START + message + iterm.PASTE_END
    assert joined.count(iterm.PASTE_START) == 1 and joined.count(iterm.PASTE_END) == 1
    # Enter is a separate write after the last piece, never part of one.
    script = "\n".join(c for flag, c in zip(calls[0], calls[0][1:]) if flag == "-e")
    assert "repeat with i from 2 to (count of argv)" in script
    assert 'write text ""' in script
    assert not any("\n" in p[-1] for p in pieces)


def test_pieces_split_between_characters_not_inside_one():
    import podbay.iterm as iterm

    pieces = iterm.paste_chunks("ä" * 3000, limit=64)
    assert "".join(pieces) == iterm.PASTE_START + "ä" * 3000 + iterm.PASTE_END
    assert all(len(p.encode()) <= 64 for p in pieces)


def test_a_short_single_line_is_typed_plain_and_a_multiline_one_is_pasted():
    import podbay.iterm as iterm

    assert iterm.paste_chunks("stop") == ["stop"]
    assert iterm.paste_chunks("cd /tmp && claude") == ["cd /tmp && claude"]
    assert iterm.paste_chunks("two\nlines") == [iterm.PASTE_START + "two\nlines" + iterm.PASTE_END]


# The 2026-10-06 faults: iTerm2 answers one Apple event at a time, and every
# podbay process queued its own. A send timed out and read as "no such tab",
# and `inventory` waited on one failed listing after another.

def test_gate_lets_one_osascript_in_at_a_time(monkeypatch):
    import fcntl
    import os

    import podbay.iterm as iterm

    monkeypatch.setattr(iterm, "GATE_WAIT", 0.2)
    ran = []
    monkeypatch.setattr(iterm.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or _FakeCompletedProcess(stdout="x"))
    fd = os.open(iterm.GATE_PATH, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        try:
            iterm._gated_run(["osascript"], 1)
        except iterm.GateBusy:
            pass
        else:
            raise AssertionError("a taken gate must not let a second call through")
        assert ran == []
    finally:
        os.close(fd)
    assert iterm._gated_run(["osascript"], 1).stdout == "x"


def test_a_timeout_is_iterm_busy_not_a_missing_tab(monkeypatch):
    import subprocess as real_subprocess

    import podbay.iterm as iterm

    def hang(cmd, **kw):
        raise real_subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(iterm.subprocess, "run", hang)
    assert iterm.send_text_result("/dev/ttys005", "hi") == "timeout"
    assert iterm.send_text("/dev/ttys005", "hi") is False


def test_send_reports_missing_only_when_iterm_answered(monkeypatch):
    import podbay.iterm as iterm

    monkeypatch.setattr(iterm.subprocess, "run", lambda cmd, **kw: _FakeCompletedProcess(stdout="false\n"))
    assert iterm.send_text_result("/dev/ttys005", "hi") == "missing"
    monkeypatch.setattr(iterm.subprocess, "run", lambda cmd, **kw: _FakeCompletedProcess(stdout="true\n"))
    assert iterm.send_text_result("/dev/ttys005", "hi") == "sent"


def test_a_failed_listing_is_not_retried_by_the_next_lister(monkeypatch):
    import subprocess as real_subprocess

    import podbay.iterm as iterm

    calls = []

    def hang(script, timeout=3.0):
        calls.append(timeout)
        raise iterm.ItermBusy("slow")

    monkeypatch.setattr(iterm, "_run_applescript", hang)
    first = iterm.ItermLister()
    first.tabs()
    first.tabs()
    second = iterm.ItermLister()  # another process, a moment later
    assert second.tabs() == {}
    assert len(calls) == 1
    assert calls[0] <= 12.0
    assert real_subprocess  # the failure is a SubprocessError, so callers catch it


def test_a_listing_another_process_took_is_shared(monkeypatch):
    import podbay.iterm as iterm

    calls = []

    def fake(script, timeout=3.0):
        calls.append(script)
        return "W | w1 | 0 | 0 | 800 | 600 | 1\nS | /dev/ttys001 | A | w1 | 1 | /x | ✳ one (python)\n"

    monkeypatch.setattr(iterm, "_run_applescript", fake)
    assert "/dev/ttys001" in iterm.ItermLister().tabs()
    assert "/dev/ttys001" in iterm.ItermLister().tabs()
    assert len(calls) == 1


def test_strip_title_removes_shell_suffix():
    assert strip_title("✳ rail-tycoon-design (zsh)") == "rail-tycoon-design"
    assert strip_title("rail-tycoon-design (zsh)") == "rail-tycoon-design"


def test_strip_title_removes_any_trailing_process_name():
    for process in ("git", "node", "uv", "vim", "ssh"):
        assert strip_title(f"✳ podbay-fix-false-finished ({process})") == "podbay-fix-false-finished"
    assert strip_title("◐ a name with (a note) inside (git)") == "a name with (a note) inside"
    assert strip_title("two words (not a process)") == "two words (not a process)"


def _timeout_send(monkeypatch, screens):
    """send_text_result times out; read_session_text returns `screens` in turn."""
    import podbay.iterm as iterm

    monkeypatch.setattr(iterm, "send_text_result", lambda tty, text, timeout=20.0: "timeout")
    monkeypatch.setattr(iterm.time, "sleep", lambda s: None)
    monkeypatch.setattr(iterm, "CONFIRM_WAIT", 0.0)
    seq = list(screens)
    monkeypatch.setattr(iterm, "read_session_text", lambda tty, max_lines=200: seq.pop(0) if len(seq) > 1 else seq[0])
    return iterm


def test_timeout_with_the_text_on_the_tab_is_sent(monkeypatch):
    iterm = _timeout_send(monkeypatch, ["old screen", "old screen\n> Please do the\n  thing now."])
    assert iterm.send_text_retrying("/dev/ttys004", "Please do the thing now.") == "sent"


def test_timeout_without_the_text_stays_timeout(monkeypatch):
    iterm = _timeout_send(monkeypatch, ["old screen", "old screen"])
    assert iterm.send_text_retrying("/dev/ttys004", "Please do the thing now.") == "timeout"


def test_old_copy_of_the_text_does_not_count_as_arrived(monkeypatch):
    screen = "> Please do the thing now."
    iterm = _timeout_send(monkeypatch, [screen, screen])
    assert iterm.send_text_retrying("/dev/ttys004", "Please do the thing now.") == "timeout"


def test_screen_prints_the_tab_text(monkeypatch, capsys):
    import podbay.app as app

    class S:
        pid = 7
        is_shell = False

    monkeypatch.setattr(app, "_find_session", lambda t: S())
    monkeypatch.setattr(app.iterm_mod, "find_tty", lambda pid: "/dev/ttys004")
    monkeypatch.setattr(app.iterm_mod, "read_session_text", lambda tty, max_lines=40: "Do you want to proceed?")
    app.cmd_screen("x", 40)
    assert "Do you want to proceed?" in capsys.readouterr().out


def test_send_clears_the_input_line_before_the_text():
    import podbay.iterm as iterm

    script = "\n".join(iterm.SEND_SCRIPT_LINES)
    clear = script.index(f"character id {iterm.CLEAR_LINE_CODE}")
    assert iterm.CLEAR_LINE_CODE == 21
    assert clear < script.index("repeat with i from 2")
    assert clear < script.index('write text ""')


AUTOCOMPACT = """\
 Autocompact now defaults to 400k tokens

 ❯ 1. Apply (all models)
   2. Apply (Opus 5.5 only)
   3. Keep 1M

 Enter to confirm · Esc to close
"""


def test_dialog_on_screen_reads_options_and_footer():
    from podbay.iterm import dialog_on_screen
    d = dialog_on_screen(AUTOCOMPACT)
    assert [o["n"] for o in d["options"]] == [1, 2, 3]
    assert d["options"][0]["selected"] and not d["options"][1]["selected"]
    assert d["options"][2]["label"] == "Keep 1M"
    assert "Enter to confirm" in d["footer"]


def test_dialog_on_screen_none_for_plain_prompt():
    from podbay.iterm import dialog_on_screen
    assert dialog_on_screen("❯ 1\n────\n  auto mode on\n") is None
    assert dialog_on_screen(None) is None


def test_key_items():
    import pytest
    from podbay.iterm import key_items
    assert key_items(["Down", "enter", "2", "esc"]) == ["\x1b[B", "<enter>", "2", "\x1b"]
    with pytest.raises(ValueError):
        key_items(["f5"])


def test_menu_with_another_verb_and_cursor_is_a_dialog():
    screen = "\n".join([
        "  Select model",
        "    1.  Default (recommended)  For complex work",
        "  ❯ 2.  Haiku ✔                Fastest",
        "  ↑/↓ to navigate · s to use this session only · enter to save · esc to cancel",
    ]) + "\n" * 20
    dialog = iterm.dialog_on_screen(screen)
    assert [(o["n"], o["selected"]) for o in dialog["options"]] == [(1, False), (2, True)]


def test_quoted_menu_footer_above_the_input_box_is_not_a_dialog():
    screen = "\n".join(["it says enter to save · esc to cancel", "───", "❯ ", "───", "  ctx:6%"])
    assert iterm.dialog_on_screen(screen) is None


def test_read_session_text_drops_the_trailing_blank_lines(monkeypatch):
    monkeypatch.setattr(iterm, "_run_applescript", lambda script, timeout: "a\nb\n" + " \n" * 40)
    assert iterm.read_session_text("/dev/ttys999", max_lines=1) == "b"
