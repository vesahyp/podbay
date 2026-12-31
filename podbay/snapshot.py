"""`podbay snapshot`: the state the phone app shows, as one JSON object
(docs/adr/0001-podbay-mobile.md). The podbay screen writes it every minute
and uploads it when it changed (mobile.py); the API hands it to the app.

    board     the board's lines by section (board.collect), each with a
              stable id and `stale` (why, or null), plus a one-line
              summary and the stale Head Jeeves lines (board.stale_lines)
    machine   power, Docker, load, memory, disk now and over 24 hours at
              10 minute steps, the user's launchd agents
    accounts  each Claude account: login end, the 5 hour and 7 day windows,
              and which account a new session should use
    nightly   every cron job wrapped by a `cronrun <label>` line in the
              crontab: one cell per night for the last 7 nights, with the
              run's exit code, length and log tail
    runs      clavesa pipeline run timings by phase: every pipeline per
              night for 30 nights, and the last 30 runs of each pipeline,
              from the runs.json file in `podbay config mobile-runs-file`
    spend     the AWS running cost per account from the report.json the
              home repo's monthly `aws-costs` run writes (`podbay config
              mobile-spend-file`): per day and service over 90 days, the
              normal level, month totals, anomalies, when each account's
              data was read and whether its last run failed
    releases  the release notes that could make clavesa smaller, from the
              release-watch.json the home repo's daily `release-watch` run
              writes (`podbay config mobile-releases-file`): the kept items
              with how each could help and when it was pushed, the last
              run, and the kept and dropped counts per source
    sites     whether the Sites tab has data: when the sites.json in
              `podbay config mobile-sites-file` last changed and its size.
              The file itself goes up on its own (mobile.SitesUploader)
              and the app fetches it only when the tab opens, so this
              snapshot stays small
    pushes    every push of the last 30 days, newest first: the Mac's
              history file (`podbay config mobile-pushes-file`) and the AWS
              alarm sender's table (`mobile-pushes-table`), with each
              alarm's state now from CloudWatch
    lines   every id the app can reply to, with the target and quote the
              API puts in front of the text; the API never takes these from
              the phone
    repos     the repos a new session can start in

Everything here is pure except the small readers at the bottom (power,
Docker, launchd, crontab, runs.json, report.json), which return None or empty when a
command is missing, so a machine without them still gets a snapshot.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import board, machine
from .model import SHELL, asks_user

VERSION = 1
NIGHTS = 7
STEP_SECONDS = 600  # the 24 hour charts: one point per 10 minutes
LOG_LINES = 40
QUOTE_CHARS = 160

# Shapes of secrets that a log line can print by mistake. Each match is
# replaced by [removed] before the snapshot leaves the Mac.
_SECRET_RES = [
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)(\s*[=:]\s*)\S+"),
    # Long runs of key characters. "/" is left out so a file path survives.
    re.compile(r"[A-Za-z0-9+=_-]{40,}"),
]


def scrub(line: str) -> str:
    """One log line with anything shaped like a key or token removed."""
    for pattern in _SECRET_RES:
        if pattern.groups >= 2:
            line = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}[removed]", line)
        else:
            line = pattern.sub("[removed]", line)
    return line


def _quote(text: str | None) -> str:
    return board.clean_line(text, QUOTE_CHARS) if text else ""


# --- board -------------------------------------------------------------------


def board_part(payload: dict, now: datetime, headlines: dict[str, dict]) -> tuple[dict, dict, list[dict], list[dict]]:
    """The board's sections for the app, the lines map entries for them,
    the stale Head Jeeves lines (board.stale_lines), and the lines held off
    for want of `was` and `now` (board.collect)."""
    held: list[dict] = []
    found = board.collect(payload, now, headlines, held)
    lines: dict[str, dict] = {}
    sections: dict[str, list[dict]] = {}
    for kind, items in found.items():
        out = []
        for item in items:
            line_id = str(item["id"])
            if not line_id:
                continue
            full = item.get("full") or ""
            out.append({
                "id": line_id, "project": item["project"], "target": item["target"], "text": item["text"],
                "link": item.get("link"), "steps": [str(s) for s in item.get("steps") or [] if str(s).strip()],
                "when": item.get("when") or "", "options": item.get("options") or [],
                "asks": bool(item.get("asks")),
                "stale": item.get("stale"),
                "was": item.get("was"), "now": item.get("now"),
                # The whole text, only when the folded text is shorter: the app unfolds on a tap.
                "full": full if full and full != item["text"] else None,
            })
            lines[line_id] = {"target": item["target"], "quote": _quote(item["text"])}
        sections[kind] = out
    return sections, lines, board.stale_lines(found, payload, headlines), held


def sessions_part(payload: dict, sections: dict) -> list[dict]:
    """Every live session but Head Jeeves and plain shells, for the app's
    Machine tab: name, target, state, whether it asks the user something,
    and its board line when it has one. Asking sessions first."""
    on_board = {str(i["id"]) for items in sections.values() for i in items}
    out = []
    for s in payload.get("sessions") or []:
        if s.get("head_jeeves") or s.get("state") == SHELL:
            continue
        sid = str(s.get("session_id") or "")
        out.append({
            "name": str(s.get("title") or s.get("name") or ""),
            "target": board._target(s),
            "state": str(s.get("state") or ""),
            "asks": asks_user(s.get("waiting_on")),
            "line": sid if sid in on_board else None,
        })
    return sorted(out, key=lambda r: (not r["asks"], r["target"]))


# --- machine -----------------------------------------------------------------


def downsample(points: list[dict], now: float, hours: int = 24, step: int = STEP_SECONDS) -> list[dict]:
    """The history at one point per `step`: the last sample in each step,
    oldest first. Steps with no sample are left out."""
    start = now - hours * 3600
    buckets: dict[int, dict] = {}
    for p in points:
        at = p.get("at")
        if not isinstance(at, (int, float)) or at < start:
            continue
        buckets[int((at - start) // step)] = p
    return [
        {"at": round(p["at"]), "load": p.get("load"), "free": p.get("free"), "disk": p.get("disk")}
        for _, p in sorted(buckets.items())
    ]


def machine_part(health: dict | None, power: dict | None, docker_up: bool | None, agents: list[dict], now: float) -> dict:
    health = health or {}
    cores = health.get("cores") or os.cpu_count() or 1
    return {
        "load": (health.get("load") or {}).get("1m"),
        "cores": cores,
        "overload_at": cores * machine.LOAD_FACTOR,
        "pressure": health.get("pressure"),
        "mem_free_mb": health.get("mem_free_mb"),
        "mem_low_mb": machine.LOW_FREE_MB,
        "disk_free_gb": health.get("disk_free_gb"),
        "disk_used_pct": health.get("disk_used_pct"),
        "disk_low_gb": machine.DISK_LOW_GIB,
        "overloaded": health.get("overloaded"),
        "power": power,
        "docker_up": docker_up,
        "agents": agents,
        "history": downsample(health.get("history") or [], now),
    }


# --- accounts ----------------------------------------------------------------


def accounts_part(quota_payload: dict | None) -> list[dict]:
    out = []
    data = quota_payload or {}
    heavy = ((data.get("suggested") or {}).get("heavy") or {}).get("account")
    for a in data.get("accounts") or []:
        windows = []
        for key, name in (("five_hour", "5 hours"), ("seven_day", "Week")):
            w = a.get(key)
            if w:
                windows.append({"name": name, "pct": w.get("used_pct"), "resets_at": w.get("resets_at")})
        for m in a.get("models") or []:
            if isinstance(m, dict) and m.get("used_pct") is not None:
                windows.append({"name": f"Week, {m.get('model') or m.get('name') or 'model'}",
                                "pct": m.get("used_pct"), "resets_at": m.get("resets_at")})
        out.append({
            "account": a.get("account"), "logged_out": bool(a.get("logged_out")),
            "login_ends_at": a.get("login_ends_at"), "windows": windows,
            "suggested": a.get("account") == heavy,
        })
    return out


# --- nightly -----------------------------------------------------------------

_CRONRUN_RE = re.compile(r"\S*/cronrun\s+(\S+)")


def _field_matches(field: str, value: int, low: int, high: int) -> bool:
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, raw = part.split("/", 1)
            step = int(raw) if raw.isdigit() else 1
        if part == "*":
            lo, hi = low, high
        elif "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(part)
        if lo <= value <= hi and (value - lo) % step == 0:
            return True
    return False


def parse_crontab(text: str) -> list[dict]:
    """The jobs that run through cronrun: label, the time of day as HH:MM,
    and the day fields, from crontab text. Other lines are left out."""
    jobs = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" in line.split()[0]:
            continue
        fields = line.split(None, 5)
        if len(fields) < 6:
            continue
        match = _CRONRUN_RE.search(fields[5])
        if not match or not fields[0].isdigit() or not fields[1].isdigit():
            continue
        jobs.append({"label": match.group(1), "minute": int(fields[0]), "hour": int(fields[1]),
                     "dom": fields[2], "month": fields[3], "dow": fields[4]})
    return jobs


def scheduled_on(job: dict, day: date) -> bool:
    cron_dow = (day.weekday() + 1) % 7  # cron: 0 is Sunday
    dow_ok = _field_matches(job["dow"], cron_dow, 0, 7) or (cron_dow == 0 and _field_matches(job["dow"], 7, 0, 7))
    return (_field_matches(job["dom"], day.day, 1, 31) and _field_matches(job["month"], day.month, 1, 12) and dow_ok)


def _read_runs(cron_dir: Path, label: str) -> list[dict]:
    """The job's runs: the .jsonl history, plus the last-run .json when the
    history does not have it yet (a job that has not run since cronrun
    started keeping history)."""
    runs: list[dict] = []
    try:
        for line in (cron_dir / f"{label}.jsonl").read_text().splitlines():
            try:
                runs.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    try:
        last = json.loads((cron_dir / f"{label}.json").read_text())
        if isinstance(last, dict) and not any(r.get("started") == last.get("started") for r in runs):
            runs.append(last)
    except (OSError, ValueError):
        pass
    return runs


def _cronrun_alive(pid, label: str) -> bool:
    """Is `pid` still the cronrun of `label`? A pid is used again after a
    while, so the command line has to match too."""
    try:
        found = subprocess.run(["/bin/ps", "-ww", "-p", str(int(pid)), "-o", "command="],
                               capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True  # no answer is no proof that it died
    return re.search(rf"cronrun[^/\s]*\s+{re.escape(label)}(\s|$)", found) is not None


def _unfinished_runs(cron_dir: Path, label: str, runs: list[dict]) -> list[dict]:
    """The runs cronrun started and has no end record for, from its start
    markers <label>.<epoch>-<pid>.running: `running` while the process
    lives, `died` once it is gone."""
    ended = {r.get("started") for r in runs}
    out = []
    for path in cron_dir.glob(f"{label}.*.running"):
        try:
            mark = json.loads(path.read_text())
            started, pid = mark["started"], int(mark["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if started not in ended:
            out.append({"started": started, "running" if _cronrun_alive(pid, label) else "died": True})
    return sorted(out, key=lambda r: str(r["started"]))


def _run_day(run: dict) -> date | None:
    try:
        return datetime.strptime(str(run.get("started"))[:19], "%Y-%m-%d %H:%M:%S").date()
    except ValueError:
        return None


def run_state(run: dict) -> str:
    if int(run.get("rc") or 0) != 0:
        return "fail"
    return "skip" if "SKIP" in str(run.get("status") or "").upper() else "ok"


def nightly_part(crontab_text: str, cron_dir: Path | None, now: datetime) -> tuple[dict, dict]:
    """One row per cronrun job, one cell per night for the last NIGHTS days
    (today last): ok, fail (also a run that died with no end record; its
    rc is None), skip, running, miss (scheduled and its time passed with
    no run), pending (later today), none (not scheduled that day) or
    unknown (before the job's first run on record)."""
    days = [(now - timedelta(days=NIGHTS - 1 - i)).date() for i in range(NIGHTS)]
    jobs = []
    lines: dict[str, dict] = {}
    for job in sorted(parse_crontab(crontab_text), key=lambda j: (j["hour"], j["minute"], j["label"])):
        runs = _read_runs(cron_dir, job["label"]) if cron_dir else []
        by_day: dict[date, dict] = {}
        for run in runs:
            d = _run_day(run)
            if d is not None:
                by_day[d] = run  # the last run of a day wins
        for run in _unfinished_runs(cron_dir, job["label"], runs) if cron_dir else []:
            d = _run_day(run)
            if d is not None and str(run["started"])[:19] >= str(by_day.get(d, {}).get("started", ""))[:19]:
                by_day[d] = run
        # Before the first run on record nothing is known: the history may
        # simply not reach back that far.
        known_from = min(by_day) if by_day else None
        cells = []
        for d in days:
            run = by_day.get(d)
            due = datetime.combine(d, datetime.min.time()).replace(hour=job["hour"], minute=job["minute"])
            if run is None and scheduled_on(job, d) and (known_from is None or d < known_from) and due <= now:
                cell = {"state": "unknown"}
            elif run is not None and run.get("running"):
                cell = {"state": "running", "started": run.get("started"), "status": "", "log": []}
            elif run is not None and run.get("died"):
                cell = {"state": "fail", "rc": None, "started": run.get("started"),
                        "status": "started, left no end record", "log": []}
            elif run is not None:
                tail = run.get("log_tail") or ([run["tail"]] if run.get("tail") else [])
                cell = {"state": run_state(run), "rc": int(run.get("rc") or 0), "started": run.get("started"),
                        "elapsed": run.get("elapsed_seconds"), "status": run.get("status") or "",
                        "log": [scrub(str(x)) for x in tail[-LOG_LINES:]]}
            elif not scheduled_on(job, d):
                cell = {"state": "none"}
            elif due > now:
                cell = {"state": "pending"}
            else:
                cell = {"state": "miss"}
            cell["day"] = d.isoformat()
            cells.append(cell)
            if cell["state"] in ("ok", "fail", "skip", "miss", "running"):
                failed = "failed, no end record" if cell.get("rc") is None else f"failed, exit {cell.get('rc')}"
                word = {"ok": "passed", "fail": failed, "skip": "skipped", "miss": "did not run",
                        "running": "running now"}[cell["state"]]
                lines[f"nightly:{job['label']}:{d.isoformat()}"] = {
                    "target": "nightly", "quote": f"{job['label']} on {d:%a %-d %b}: {word}"}
        names = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        dow = "" if job["dow"] == "*" else f"{names[int(job['dow'])] if job['dow'].isdigit() and int(job['dow']) < 8 else job['dow']} "
        jobs.append({"label": job["label"], "at": f"{dow}{job['hour']:02d}:{job['minute']:02d}", "cells": cells})
    return {"days": [d.isoformat() for d in days], "jobs": jobs}, lines


# --- clavesa runs ------------------------------------------------------------


# The phases of one run, in the order the app stacks them. "nodes" is the
# whole node time of a run made before clavesa v2.22.0, which has no
# per-node phases; "bookkeeping" is what the phases do not cover.
RUN_PHASES = ["startup", "metastore", "spark", "reads", "transform", "writes", "stats", "nodes", "bookkeeping"]
RUN_NIGHTS = 30  # the all-pipelines chart
RUN_KEEP = 30  # runs per pipeline chart
RUN_MEDIAN_OF = 7  # the runs before the latest that its median is taken from


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def run_phases(run: dict) -> list[float]:
    """Minutes per RUN_PHASES for one run of `clavesa pipeline timings`.
    Startup is the run's own setup steps; spark, reads, transform, writes
    and stats add up the nodes' own phases; bookkeeping is the rest of the
    total, never below zero."""
    p = run.get("phases") or {}
    nodes = [n for n in run.get("nodes") or [] if isinstance(n, dict)]
    timed = [n["timing"]["phases"] for n in nodes if isinstance(n.get("timing"), dict) and isinstance(n["timing"].get("phases"), dict)]

    def nodes_sum(key: str) -> float:
        return sum(_num(ph.get(key)) for ph in timed)

    v = dict.fromkeys(RUN_PHASES, 0.0)
    v["startup"] = sum(_num(p.get(k)) for k in ("startup", "prepare", "lock", "image", "container", "boot"))
    v["metastore"] = _num(p.get("metastore"))
    if timed:
        v["spark"] = nodes_sum("spark_session") + nodes_sum("catalog")
        v["reads"] = _num(p.get("inputs")) + nodes_sum("inputs")
        v["transform"] = nodes_sum("transform")
        v["writes"] = nodes_sum("write")
        v["stats"] = nodes_sum("stats")
    else:
        v["nodes"] = _num(p.get("nodes"))
    v["bookkeeping"] = max(0.0, _num(run.get("total_ms")) - sum(v.values()))
    return [round(v[k] / 60000, 2) for k in RUN_PHASES]


def runs_part(runs_json: dict | None) -> dict | None:
    """The clavesa run timings for the app's Nightly tab, from the
    runs.json the home repo's `runs-export` writes: every pipeline per
    night for RUN_NIGHTS nights ending at the latest run, and one chart per
    pipeline with its last RUN_KEEP runs, the latest run time and the
    median of the RUN_MEDIAN_OF runs before it. Minutes per phase in
    RUN_PHASES order."""
    if not runs_json:
        return None
    runs = sorted((r for r in runs_json.get("runs") or [] if isinstance(r, dict) and r.get("started_at")),
                  key=lambda r: str(r["started_at"]))
    if not runs:
        return None
    per_day: dict[str, dict] = {}
    groups: dict[str, list[dict]] = {}
    for r in runs:
        day = str(r["started_at"])[:10]
        v = run_phases(r)
        failed = r.get("status") != "SUCCEEDED"
        a = per_day.setdefault(day, {"v": [0.0] * len(RUN_PHASES), "n": 0, "f": 0, "pipes": set()})
        a["v"] = [x + y for x, y in zip(a["v"], v)]
        a["n"] += 1
        a["f"] += int(failed)
        a["pipes"].add(f"{r.get('workspace')}/{r.get('pipeline')}")
        groups.setdefault(f"{r.get('workspace') or '?'} · {r.get('pipeline') or '?'}", []).append(
            {"at": str(r["started_at"])[:16].replace("T", " "), "f": int(failed), "ms": int(_num(r.get("total_ms"))), "v": v})
    last = date.fromisoformat(str(runs[-1]["started_at"])[:10])
    nights = []
    for i in range(RUN_NIGHTS - 1, -1, -1):
        d = (last - timedelta(days=i)).isoformat()
        a = per_day.get(d)
        nights.append({"d": d, "n": a["n"], "f": a["f"], "p": len(a["pipes"]), "v": [round(x, 2) for x in a["v"]]} if a
                      else {"d": d, "n": 0, "f": 0, "p": 0, "v": []})
    pipelines = []
    for name, rs in groups.items():
        prev = [x["ms"] for x in rs[-RUN_MEDIAN_OF - 1:-1]]
        prev.sort()
        median = (prev[len(prev) // 2] if len(prev) % 2 else (prev[len(prev) // 2 - 1] + prev[len(prev) // 2]) / 2) if prev else None
        pipelines.append({"name": name, "latest_ms": rs[-1]["ms"], "median_ms": median, "median_of": len(prev),
                          "runs": [{k: x[k] for k in ("at", "f", "v")} for x in rs[-RUN_KEEP:]]})
    pipelines.sort(key=lambda g: -g["latest_ms"])
    return {"generated_at": runs_json.get("generated_at"), "phases": RUN_PHASES, "count": len(runs),
            "nights": nights, "pipelines": pipelines}


# --- AWS spend ----------------------------------------------------------------

SPEND_MONTH_KEYS = ("month", "days", "running", "anomalies", "one-off", "tax", "credit", "through")


def spend_part(report: dict | None) -> dict | None:
    """The AWS cost report for the app's Costs screen, from the
    report.json of the home repo's `aws-costs` (run monthly by cron). Per
    account: the running cost per service per day (USD, the chart),
    the normal level per day (the 14-day median, the band's middle), the
    last full month and the month to date, the anomalies, `fetched` (when
    Cost Explorer was read) and `stale` (why the last run kept old data, or
    null). Usage types and domains stay out: the anomaly lines name them."""
    if not isinstance(report, dict):
        return None
    accounts = []
    for a in report.get("accounts") or []:
        if not isinstance(a, dict) or not isinstance(a.get("chart"), dict):
            continue
        c = a["chart"]
        days = [str(d) for d in c.get("days") or []]
        series = {str(k): [round(_num(x), 3) for x in v] for k, v in (c.get("series") or {}).items()
                  if isinstance(v, list) and len(v) == len(days) and any(_num(x) >= 0.0005 for x in v)}
        band = c.get("band") or []
        normal = [round(_num(b[1]), 3) if isinstance(b, (list, tuple)) and len(b) > 1 else 0.0 for b in band]

        def month(m: object) -> dict | None:
            return {k: m.get(k) for k in SPEND_MONTH_KEYS if k in m} if isinstance(m, dict) else None

        accounts.append({
            "profile": str(a.get("profile") or "?"),
            "fetched": a.get("fetched") or report.get("generated"),
            "stale": a.get("stale") or None,
            "normal_per_day": _num(a.get("normal_per_day")),
            "last_month": month(a.get("last_month")),
            "this_month": month(a.get("this_month")),
            "anomalies": [{k: x.get(k) for k in ("kind", "service", "start", "end", "excess", "usage_types")}
                          for x in a.get("anomalies") or [] if isinstance(x, dict)],
            "days": days,
            "series": series,
            "normal": normal if len(normal) == len(days) else [],
        })
    if not accounts:
        return None
    return {"generated": report.get("generated"), "accounts": accounts}


# --- release watch ------------------------------------------------------------

RELEASE_USES = ("remove", "runner", "simplify", "nothing yet")
RELEASE_ITEM_KEYS = ("id", "source", "group", "date", "title", "link", "use", "part", "why", "breaks", "found", "pushed_at")
RELEASE_RUN_KEYS = ("at", "read", "new", "kept", "model", "model_calls", "seconds", "errors", "gaps")
RELEASE_MAX_ITEMS = 200


def releases_part(report: dict | None) -> dict | None:
    """The release notes that could make clavesa smaller, for the app's
    Release watch screen, from the release-watch.json the home repo's daily
    `release-watch` run writes. The items newest first, each with how it
    could help (remove, runner, simplify, nothing yet) and when it was
    pushed; the last run; and the kept and dropped counts per source over
    the runs in the file, so what was left out stays visible."""
    if not isinstance(report, dict):
        return None
    items = []
    for it in report.get("items") or []:
        if not isinstance(it, dict) or not it.get("title"):
            continue
        x = {k: it.get(k) for k in RELEASE_ITEM_KEYS}
        if x["use"] not in RELEASE_USES:
            x["use"] = "nothing yet"
        x["breaks"] = x["breaks"] is True
        items.append(x)
    order = {u: i for i, u in enumerate(RELEASE_USES)}
    items.sort(key=lambda x: (str(x.get("date") or ""), -order[x["use"]]), reverse=True)
    sources: dict[str, dict] = {}
    for run in report.get("runs") or []:
        for name, c in ((run or {}).get("per_source") or {}).items():
            s = sources.setdefault(str(name), {"source": str(name), "kept": 0, "dropped": 0})
            s["kept"] += int(_num((c or {}).get("kept")))
            s["dropped"] += int(_num((c or {}).get("dropped")))
    last = report.get("last_run") or {}
    return {
        "generated": report.get("generated"),
        "window_days": report.get("window_days"),
        "last_run": {k: last.get(k) for k in RELEASE_RUN_KEYS},
        "last_push": report.get("last_push"),
        "sources": sorted(sources.values(), key=lambda s: -(s["kept"] + s["dropped"])),
        "items": items[:RELEASE_MAX_ITEMS],
    }


# --- push history -------------------------------------------------------------

PUSH_DAYS = 30
PUSH_MAX_ITEMS = 300
PUSH_BODY_CHARS = 600


def push_kind(entry: dict) -> str:
    """Which sender a push came from, by its tag: head-jeeves (podbay
    notify), nightly (cronrun, cron-digest and the other jobs' watchers),
    release-watch, alarm (a CloudWatch alarm through the AWS sender), aws
    (another AWS message, such as a budget) or other."""
    tag = str(entry.get("tag") or "")
    if entry.get("source") == "aws":
        return "alarm" if entry.get("alarm") else "aws"
    if tag == "head-jeeves":
        return "head-jeeves"
    if tag == "release-watch":
        return "release-watch"
    if tag.startswith("cron-") or tag in ("clavesawatch", "dnswatch"):
        return "nightly"
    return "other"


def pushes_part(entries: list[dict], alarm_states: dict[str, str] | None, now: datetime) -> dict:
    """Every push of the last PUSH_DAYS days, newest first, from the Mac's
    history file and the AWS sender's table together. An alarm push gets
    `state_now` from CloudWatch (ALARM, OK, INSUFFICIENT_DATA, or None
    when unknown), so an alarm that was fixed does not look open."""
    cutoff = now.timestamp() - PUSH_DAYS * 86400
    items = []
    seen = set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        try:
            at = float(e.get("at") or 0)
        except (TypeError, ValueError):
            continue
        if at < cutoff or not e.get("title"):
            continue
        # The AWS sender's retries of one SNS message are one push.
        key = ("sns", str(e["message_id"])) if e.get("message_id") else (round(at, 3), str(e.get("title")))
        if key in seen:
            continue
        seen.add(key)
        kind = push_kind(e)
        x = {
            "at": round(at),
            "title": scrub(str(e.get("title")))[:200],
            "body": "\n".join(scrub(line) for line in str(e.get("body") or "").splitlines())[:PUSH_BODY_CHARS],
            "url": str(e.get("url") or ""),
            "tag": str(e.get("tag") or ""),
            "kind": kind,
            "source": str(e.get("source") or ""),
            "delivered": int(_num(e.get("delivered"))),
        }
        if kind == "alarm":
            name, region = str(e.get("alarm")), str(e.get("region") or "")
            x["alarm"] = name
            x["state"] = str(e.get("state") or "")
            x["state_now"] = (alarm_states or {}).get(f"{region}/{name}")
        items.append(x)
    items.sort(key=lambda x: x["at"], reverse=True)
    return {"days": PUSH_DAYS, "items": items[:PUSH_MAX_ITEMS]}


# --- the whole object --------------------------------------------------------


def build(
    *,
    payload: dict,
    headlines: dict[str, dict],
    quota_payload: dict | None,
    health: dict | None,
    power: dict | None,
    docker_up: bool | None,
    agents: list[dict],
    crontab_text: str,
    cron_dir: Path | None,
    runs_json: dict | None,
    spend_json: dict | None = None,
    releases_json: dict | None = None,
    push_entries: list[dict] | None = None,
    alarm_states: dict[str, str] | None = None,
    repos: list[str] | None = None,
    sites: dict | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now()
    sections, lines, stale, held = board_part(payload, now, headlines)
    nightly, nightly_lines = nightly_part(crontab_text, cron_dir, now)
    lines.update(nightly_lines)
    lines["machine"] = {"target": "machine", "quote": "the Mac"}
    # The Thread tab's chat: a message to Head Jeeves himself, about no line.
    lines["head-jeeves"] = {"target": "head-jeeves", "quote": ""}
    repos = sorted(set(repos or []) | {str(s.get("work_repo") or s.get("repo")) for s in payload.get("sessions") or []
                                       if s.get("work_repo") or s.get("repo")})
    decisions = len(sections.get("decision", []))
    working = len(sections.get("progress", []))
    summary = " ".join(x for x in (
        ("1 decision waits for you." if decisions == 1 else f"{decisions} decisions wait for you.") if decisions else "Nothing waits on you.",
        (f"{working} in progress." if working else ""),
    ) if x)
    return {
        "v": VERSION,
        "generated_at": round(now.timestamp()),
        "mac": payload.get("mac") or "",
        "board": {"sections": sections, "summary": summary, "stale": stale, "incomplete": held},
        "machine": machine_part(health, power, docker_up, agents, now.timestamp()),
        "sessions": sessions_part(payload, sections),
        "accounts": accounts_part(quota_payload),
        "nightly": nightly,
        "runs": runs_part(runs_json),
        "spend": spend_part(spend_json),
        "releases": releases_part(releases_json),
        "pushes": pushes_part(push_entries or [], alarm_states, now),
        "sites": sites,
        "lines": lines,
        "repos": repos,
    }


def fingerprint(state: dict) -> str:
    """What decides whether the snapshot changed: everything except the
    time it was made."""
    return json.dumps({k: v for k, v in state.items() if k != "generated_at"}, sort_keys=True, default=str)


# --- readers -----------------------------------------------------------------


def _run(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


_BATT_RE = re.compile(r"(\d+)%;\s*([^;]+);")


def parse_power(out: str) -> dict | None:
    """`pmset -g batt`: the power source and, on a laptop, the charge."""
    if not out.strip():
        return None
    source = "cable" if "AC Power" in out else "battery" if "Battery Power" in out else None
    match = _BATT_RE.search(out)
    return {"source": source, "percent": int(match.group(1)) if match else None,
            "state": match.group(2).strip() if match else None}


def read_power() -> dict | None:
    return parse_power(_run(["pmset", "-g", "batt"]))


def read_docker() -> bool | None:
    """True when the Docker daemon answers, False when it does not, None
    when there is no docker command."""
    for path in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker"):
        if os.path.exists(path):
            try:
                return subprocess.run([path, "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                                      timeout=6).returncode == 0
            except (OSError, subprocess.SubprocessError):
                return False
    return None


def read_agents(directory: Path | None = None) -> list[dict]:
    """The user's own launchd agents (~/Library/LaunchAgents): label,
    whether a process runs now, and the last exit status."""
    directory = directory or Path.home() / "Library" / "LaunchAgents"
    labels = []
    for plist in sorted(directory.glob("*.plist")):
        try:
            label = plistlib.loads(plist.read_bytes()).get("Label")
        except Exception:  # noqa: BLE001 -- one bad plist must not hide the rest
            continue
        if label:
            labels.append(label)
    listing: dict[str, tuple[str, str]] = {}
    for line in _run(["launchctl", "list"]).splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3:
            listing[parts[2]] = (parts[0], parts[1])
    out = []
    for label in labels:
        pid, status = listing.get(label, ("", ""))
        out.append({"label": label.rsplit(".", 1)[-1], "loaded": label in listing,
                    "running": pid not in ("", "-"), "last_exit": int(status) if status.lstrip("-").isdigit() else None})
    return out


def read_repos(parent: Path) -> list[str]:
    """The git repos in `parent` (sources.REPOS_DIR): where a new session
    can start."""
    try:
        return sorted(p.name for p in parent.iterdir() if (p / ".git").exists() and not p.name.startswith("."))
    except OSError:
        return []


def read_crontab() -> str:
    return _run(["crontab", "-l"])


_json_cache: dict[str, dict] = {}


def read_json_file(path: str | None) -> dict | None:
    """A JSON file the home repo writes (runs.json, the AWS cost
    report.json), read again only when its size or modification time
    changes. A missing or broken file gives None."""
    if not path:
        return None
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    cached = _json_cache.get(str(p))
    if not cached or cached["key"] != key:
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            data = None
        cached = _json_cache[str(p)] = {"key": key, "data": data}
    return cached["data"]


def read_sites_stamp(path: str | None) -> dict | None:
    """When the sites.json in `podbay config mobile-sites-file` last
    changed and its size, or None when there is no such file. Only a stat:
    the file is several megabytes and the snapshot is built every minute."""
    if not path:
        return None
    try:
        st = Path(path).expanduser().stat()
    except OSError:
        return None
    return {"updated_at": int(st.st_mtime), "bytes": st.st_size} if st.st_size else None


def read_runs_json(path: str | None) -> dict | None:
    """runs.json from `podbay config mobile-runs-file`."""
    return read_json_file(path)


def read_spend_json(path: str | None) -> dict | None:
    """The AWS cost report.json from `podbay config mobile-spend-file`."""
    return read_json_file(path)


def read_releases_json(path: str | None) -> dict | None:
    """release-watch.json from `podbay config mobile-releases-file`."""
    return read_json_file(path)


_lines_cache: dict[str, dict] = {}


def read_pushes_file(path: str | None) -> list[dict]:
    """The Mac's push history (`podbay config mobile-pushes-file`), one JSON
    object per line, read again only when the file changes. Broken lines
    are skipped."""
    if not path:
        return []
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except OSError:
        return []
    key = (st.st_mtime_ns, st.st_size)
    cached = _lines_cache.get(str(p))
    if not cached or cached["key"] != key:
        rows = []
        try:
            for line in p.read_text(errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
        except OSError:
            rows = []
        cached = _lines_cache[str(p)] = {"key": key, "data": rows}
    return cached["data"]


# The AWS reads run on the snapshot's worker thread once a minute, but ask
# AWS at most every AWS_EVERY seconds: an alarm push is rare, and the state
# of an alarm a few minutes late is still right enough to read. A failed
# read keeps the last good answer, so a network gap does not empty the list.
AWS_EVERY = 300
_aws_cache: dict[str, dict] = {}


def _aws_client(service: str, region: str | None = None):
    from botocore.config import Config

    from . import mobile

    return mobile.session().client(service, region_name=region,
                                   config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2}))


def _cached(key: str, fetch, now: float):
    hit = _aws_cache.get(key)
    if hit and now - hit["at"] < AWS_EVERY:
        return hit["data"]
    try:
        data = fetch()
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning("snapshot: %s read failed: %s", key.split(":")[0], exc)
        data = hit["data"] if hit else None
    _aws_cache[key] = {"at": now, "data": data}
    return data


def read_pushes_table(table: str | None, now: float | None = None) -> list[dict]:
    """The AWS alarm sender's copies of its pushes (`podbay config
    mobile-pushes-table`): one Query of the "push" partition, the last
    PUSH_DAYS days, newest first."""
    if not table:
        return []
    now = now or datetime.now().timestamp()

    def fetch() -> list[dict]:
        since = datetime.fromtimestamp(now - PUSH_DAYS * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        client = _aws_client("dynamodb")
        rows, start = [], None
        while len(rows) < PUSH_MAX_ITEMS:
            kw = {"TableName": table, "KeyConditionExpression": "pk = :p AND sk >= :s", "ScanIndexForward": False,
                  "ExpressionAttributeValues": {":p": {"S": "push"}, ":s": {"S": since}}}
            if start:
                kw["ExclusiveStartKey"] = start
            out = client.query(**kw)
            for item in out.get("Items") or []:
                rows.append({k: (v.get("S") if "S" in v else float(v["N"]) if "N" in v else None) for k, v in item.items()})
            start = out.get("LastEvaluatedKey")
            if not start:
                break
        return rows

    return _cached(f"dynamodb:{table}", fetch, now) or []


def read_alarm_states(entries: list[dict], now: float | None = None) -> dict[str, str]:
    """The state now of every alarm named in `entries`, as
    {"<region>/<name>": "ALARM" | "OK" | "INSUFFICIENT_DATA"}. An alarm that
    no longer exists is left out, so the app says its state is unknown."""
    wanted: dict[str, set[str]] = {}
    for e in entries:
        if e.get("alarm") and e.get("region"):
            wanted.setdefault(str(e["region"]), set()).add(str(e["alarm"]))
    if not wanted:
        return {}
    now = now or datetime.now().timestamp()
    states: dict[str, str] = {}
    for region, names in wanted.items():
        names_sorted = sorted(names)

        def fetch(region=region, names_sorted=names_sorted) -> dict[str, str]:
            client = _aws_client("cloudwatch", region)
            got: dict[str, str] = {}
            for i in range(0, len(names_sorted), 100):
                out = client.describe_alarms(AlarmNames=names_sorted[i:i + 100], AlarmTypes=["MetricAlarm", "CompositeAlarm"])
                for a in (out.get("MetricAlarms") or []) + (out.get("CompositeAlarms") or []):
                    got[f"{region}/{a['AlarmName']}"] = a["StateValue"]
            return got

        states.update(_cached(f"cloudwatch:{region}:{','.join(names_sorted)}", fetch, now) or {})
    return states
