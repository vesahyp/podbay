"""Podbay's own settings: a small JSON file at ~/.config/podbay/config.json,
written by `podbay config <key> <value>` and read once at start.

Keys:
  home_repo   the repo under ~/Repositories every session is launched from.
              `o` offers it as the directory, and a tool call that only reads
              there says nothing about where the work is, so it counts in the
              Repos column only when edited. Empty when no repo plays that role.
  voice       on | off: whether HAL remarks on what changed (a session
              finished, asked, stalled, ended, a quota ran hot) as toasts.
              Default on.
  head_jeeves  on | off: whether podbay keeps a Head Jeeves session running
              (a Claude Code session named head-jeeves, started from the home
              repo, see skills/head-jeeves) and sends it work: every event
              HAL toasts, and a checkup when a session turns heated.
              Default off: it is a session that spends tokens.
  head_jeeves_model  the model Head Jeeves runs on (`claude --model`), used
              at every start and restart. Default opus[1m]: Opus with the 1M
              token window, because 400k fills up too fast for a session that
              carries every conversation. A model with the [1m] tag also
              starts with --autocompact 1M: without it Claude Code 2.1.334+
              auto-compacts 1M models at near 400K, and the context percent
              counts against that. Any alias or full id works. The old
              key review_model is still read when this one is unset.
  head_jeeves_account  the account label he runs as (see accounts.py), so
              he is the session your phone shows when that account bridges
              at startup. Default: the default account.
  head_jeeves_compact_at  the context use, in percent, at which podbay sends
              Head Jeeves `/head-jeeves precompact` once he is idle (his turn
              ended, nothing podbay sent him is unanswered), then `/compact`
              once he has answered it, at most once per 30 minutes, so
              the session the phone is bridged to never fills up and never
              has to be replaced. Default 60; 0 or off never compacts.
  notify_command  the command `podbay notify <text>` runs with the text as
              its last argument, to push one line to the user's phone (a
              script with fixed arguments, split like a shell line). Empty,
              the default, means off: nothing is sent.

  never_suggest_models  comma-separated model aliases `podbay accounts` and
              `podbay open` never suggest (quota.py); heavy work falls back
              to the next model on the same account. Unset means fable (it
              spends quota too fast, 2026-10-31); "none" allows every model.

  mobile      on | off: whether the screen uploads the state snapshot for
              the phone app and delivers the app's messages to Head Jeeves
              (mobile.py, docs/adr/0001-podbay-mobile.md). Default off.
  mobile_profile  the AWS profile for that; empty uses the default chain.
  mobile_bucket, mobile_table  the snapshot bucket and the message table;
              defaults podbay-mobile-state and podbay-mobile, the names in
              infra/mobile.tf.
  mobile_cron_dir  where `cronrun` keeps <job>.json and <job>.jsonl, for
              the Nightly tab. Empty leaves the run cells empty.
  mobile_runs_file  the runs.json file `clavesa pipeline timings --all`
              wrote (the home repo's runs-export), for the run timings
              charts on the Nightly tab. Empty leaves them out.
  mobile_spend_file  the AWS cost report.json the home repo's monthly
              aws-costs run writes, for the Costs screen (Machine tab).
              Empty leaves it out.
  mobile_releases_file  the release-watch.json the home repo's daily
              release-watch run writes, for the Release watch screen
              (Nightly tab). Empty leaves it out.
  mobile_sites_file  the sites.json the home repo's nightly sites run
              writes (every site's visits, errors and Search Console rows),
              for the Sites tab. The screen uploads it on its own when it
              changes, and the app fetches it only when the tab opens.
              Empty hides the tab.
  mobile_pushes_file  the push history the Mac's push sender writes, one
              JSON line per push, for the Pushes tab. Empty leaves it out.
  mobile_pushes_table  the DynamoDB table where the AWS alarm sender
              keeps its copy of each push, read with mobile_profile; the
              alarms in it get their state now from CloudWatch. Empty
              leaves those pushes out.
  mobile_url the app's address. `podbay notify` then links to the app,
              and `--line <id>` to one line in it.
  mobile_push_command  the command that registers the app's Web Push
              subscription with the push sender; it gets the subscription
              as JSON on stdin. Empty: the app's subscription is kept in the
              table and not registered.

  user_name   how HAL addresses you, in the splash, the shutdown and every
              remark. The screen asks for it at the first start and saves
              it here; set it again to change it, clear it ("") to be asked
              again. PODBAY_USER in the environment overrides it.

PODBAY_HOME_REPO in the environment overrides the file, for a one-off run.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "podbay" / "config.json"
KEYS = {
    "home-repo": "home_repo",
    "voice": "voice",
    "head-jeeves": "head_jeeves",
    "head-jeeves-account": "head_jeeves_account",
    "head-jeeves-compact-at": "head_jeeves_compact_at",
    "head-jeeves-model": "head_jeeves_model",
    "notify-command": "notify_command",
    "user-name": "user_name",
    "never-suggest-models": "never_suggest_models",
    "spare-terminals": "spare_terminals",
    "mobile": "mobile",
    "mobile-profile": "mobile_profile",
    "mobile-bucket": "mobile_bucket",
    "mobile-table": "mobile_table",
    "mobile-cron-dir": "mobile_cron_dir",
    "mobile-runs-file": "mobile_runs_file",
    "mobile-spend-file": "mobile_spend_file",
    "mobile-releases-file": "mobile_releases_file",
    "mobile-sites-file": "mobile_sites_file",
    "mobile-pushes-file": "mobile_pushes_file",
    "mobile-pushes-table": "mobile_pushes_table",
    "mobile-url": "mobile_url",
    "mobile-push-command": "mobile_push_command",
}


def mobile_on(path: Path | None = None) -> bool:
    return str(read(path).get("mobile") or "off") == "on"


def mobile_setting(field: str, default: str = "", path: Path | None = None) -> str:
    """One of the mobile_* settings, or `default`."""
    return str(read(path).get(field) or default)


def read(path: Path | None = None) -> dict:
    path = path or CONFIG_PATH
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write(data: dict, path: Path | None = None) -> None:
    """Atomic, like every other file podbay writes."""
    path = path or CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".json.tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def set_value(key: str, value: str | None, path: Path | None = None) -> dict:
    """Set a key (by its command-line name) or clear it with None."""
    field = KEYS[key]
    data = read(path)
    if value is None or value == "":
        data.pop(field, None)
    else:
        data[field] = value
    write(data, path)
    return data


def voice_mode(path: Path | None = None) -> str:
    return "off" if str(read(path).get("voice") or "on") == "off" else "on"


def head_jeeves_on(path: Path | None = None) -> bool:
    return str(read(path).get("head_jeeves") or "off") == "on"




HEAD_JEEVES_MODEL = "opus[1m]"


def head_jeeves_model(path: Path | None = None) -> str:
    data = read(path)
    return str(data.get("head_jeeves_model") or data.get("review_model") or "") or HEAD_JEEVES_MODEL


def head_jeeves_account(path: Path | None = None) -> str | None:
    return str(read(path).get("head_jeeves_account") or "") or None


HEAD_JEEVES_COMPACT_AT = 60


def head_jeeves_compact_at(path: Path | None = None) -> int:
    """The percent of context use that triggers a compact; 0 means never.
    An unreadable value is the default, never a crash at startup."""
    raw = str(read(path).get("head_jeeves_compact_at", "")).strip().lower()
    if raw == "":
        return HEAD_JEEVES_COMPACT_AT
    if raw == "off":
        return 0
    try:
        return max(0, min(100, int(float(raw))))
    except ValueError:
        return HEAD_JEEVES_COMPACT_AT


SPARE_TERMINALS = 3


def spare_terminals(path: Path | None = None) -> int:
    """How many free terminals podbay keeps; it closes the oldest extras.
    An unreadable value is the default."""
    raw = str(read(path).get("spare_terminals", "")).strip()
    if raw == "":
        return SPARE_TERMINALS
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return SPARE_TERMINALS


def notify_command(path: Path | None = None) -> str:
    return str(read(path).get("notify_command") or "")


def home_repo(path: Path | None = None) -> str:
    env = os.environ.get("PODBAY_HOME_REPO")
    if env is not None:
        return env
    return str(read(path).get("home_repo") or "")


def user_name(path: Path | None = None) -> str:
    return str(read(path).get("user_name") or "").strip()


def never_suggest_models(path: Path | None = None) -> list[str]:
    raw = str(read(path).get("never_suggest_models") or "fable").strip().lower()
    if raw == "none":
        return []
    return [m.strip() for m in raw.split(",") if m.strip()]
