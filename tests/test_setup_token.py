"""The 1-year setup-token: it wins over the /login item, podbay reads only
its end date, and the launch line reads the token from the keychain so it
is never typed."""

import subprocess
import time

from podbay import accounts
from podbay.accounts import Account

from .test_login import LOGGED_OUT, _accounts


def test_a_token_that_has_not_ended_is_the_accounts_login(tmp_path):
    default, _ = _accounts(tmp_path)
    end = time.time() + 300 * 86400
    credential = accounts.read_credential(default, lambda s: '{"claudeAiOauth": {}}', lambda a: end)
    assert not accounts.credential_logged_out(credential)
    assert accounts.login_deadline(credential) == int(end * 1000) / 1000
    assert accounts.SETUP_TOKEN == credential["claudeAiOauth"]["accessToken"]


def test_an_ended_token_falls_back_to_the_login_item(tmp_path):
    import json

    default, _ = _accounts(tmp_path)
    credential = accounts.read_credential(default, lambda s: json.dumps(LOGGED_OUT), lambda a: time.time() - 60)
    assert accounts.credential_logged_out(credential)
    assert not accounts.has_token(default, lambda a: time.time() - 60)
    assert not accounts.has_token(default, lambda a: None)


def test_token_end_is_read_from_the_comment_never_the_secret(monkeypatch, tmp_path):
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, '    "icmt"<blob>="ends=2027-12-03"\n', "")

    monkeypatch.setattr(accounts.subprocess, "run", run)
    end = accounts._read_token_end(Account("claude", tmp_path / ".claude"))
    assert time.strftime("%Y-%m-%d", time.localtime(end)) == "2027-12-03"
    assert "-w" not in seen[0]
    assert seen[0][seen[0].index("-a") + 1] == str(tmp_path / ".claude")


def test_the_launch_line_reads_the_token_in_the_shell(tmp_path):
    default, personal = _accounts(tmp_path)
    assert default.command_prefix() == ""
    line = default.command_prefix(token=True)
    assert line.startswith('CLAUDE_CODE_OAUTH_TOKEN="$(security find-generic-password -s claude-setup-token -a ')
    assert line.endswith(' -w)" ')
    other = personal.command_prefix(token=True)
    assert "CLAUDE_CONFIG_DIR=" in other and other.index("CLAUDE_CODE_OAUTH_TOKEN") < other.index("CLAUDE_CONFIG_DIR")
