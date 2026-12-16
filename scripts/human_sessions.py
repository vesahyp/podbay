#!/usr/bin/env python3
"""Human sessions per day in both pipelines' events tables (make human-sessions).

The board's count: distinct session ids per day over the rows that are not
bots (podbay-traffic sql/daily.sql, podbay-mobile-traffic sql/app_json.sql).
Run it before and after a clavesa upgrade, on the same logs: the before
right after a pipeline run with the old code, the after right after the
rerun with the new code.

    human_sessions.py            JSON {pipeline: {day: sessions}} to stdout
    human_sessions.py OLD.json   also print the days that moved against OLD,
                                 over the days that both have

Two checks go to stderr each time: the sessions that have both a bot row
and a human row (clavesa v2.34.2 gives one verdict per session, so there
must be none), and the page requests with no session per bot name (a
datacenter address alone makes such a row a bot, so "datacenter" is there).
"""

from __future__ import annotations

import json
import subprocess
import sys

PIPELINES = ("podbay_traffic", "podbay_mobile_traffic")
TABLE = "clavesa_podbay_traffic__{t}.events"
SESSIONS = """SELECT CAST(day AS STRING) AS day, count(DISTINCT sid) AS n FROM {table}
WHERE NOT is_bot AND sid IS NOT NULL GROUP BY day ORDER BY day"""
MIXED = """SELECT count(*) FROM (SELECT sid FROM {table} WHERE sid IS NOT NULL
GROUP BY sid HAVING count(DISTINCT is_bot) > 1)"""
NO_SESSION = """SELECT bot_name, count(*) FROM {table} WHERE sid IS NULL OR sid = ''
GROUP BY bot_name ORDER BY 2 DESC"""


def query(sql: str) -> list[list]:
    res = subprocess.run(["clavesa", "query", "--json", sql], capture_output=True, text=True)
    line = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
    if res.returncode or not line.startswith("{"):
        sys.exit(f"query failed: {res.stderr.strip() or res.stdout.strip()}\n{sql}")
    return json.loads(line)["rows"]


def counts() -> dict[str, dict[str, int]]:
    return {t: {d: int(n) for d, n in query(SESSIONS.format(table=TABLE.format(t=t)))} for t in PIPELINES}


def checks() -> None:
    for t in PIPELINES:
        table = TABLE.format(t=t)
        mixed = int(query(MIXED.format(table=table))[0][0])
        rows = ", ".join(f"{name or 'human'} {n}" for name, n in query(NO_SESSION.format(table=table)))
        print(f"{t}: sessions both bot and human: {mixed}; rows with no session: {rows or 'none'}", file=sys.stderr)


def main(argv: list[str]) -> None:
    now = counts()
    print(json.dumps(now, indent=1))
    checks()
    if argv:
        old = json.loads(open(argv[0]).read())
        for t in PIPELINES:
            a, b = old.get(t, {}), now[t]
            both = sorted(set(a) & set(b))
            moved = [d for d in both if a[d] != b[d]]
            print(f"{t}: {len(both)} days in both, {sum(a[d] for d in both)} -> {sum(b[d] for d in both)} sessions,"
                  f" {len(moved)} days moved", file=sys.stderr)
            for d in moved:
                print(f"  {d}: {a[d]} -> {b[d]}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
