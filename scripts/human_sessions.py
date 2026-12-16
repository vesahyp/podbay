#!/usr/bin/env python3
"""Human sessions per day in both pipelines' events tables (make human-sessions).

A human session is a session id with no bot row, filed under its first day:
the same count as clavesa's bot-classifier baseline
(clavesa-dev docs/reviews/2026-12-16-bot-classifier/baseline-v2.34.0.json).
Run it before and after a clavesa upgrade and compare.

    human_sessions.py            JSON {pipeline: {day: sessions}} to stdout
    human_sessions.py OLD.json   also print the days that moved against OLD
"""

from __future__ import annotations

import json
import subprocess
import sys

PIPELINES = ("podbay_traffic", "podbay_mobile_traffic")
SQL = """SELECT CAST(day AS STRING) AS day, count(*) AS n FROM (
  SELECT sid, min(day) AS day FROM clavesa_podbay_traffic__{t}.events
  WHERE sid IS NOT NULL AND sid <> '' GROUP BY sid HAVING max(CAST(is_bot AS INT)) = 0
) GROUP BY day ORDER BY day"""


def counts() -> dict[str, dict[str, int]]:
    out = {}
    for t in PIPELINES:
        res = subprocess.run(["clavesa", "query", "--json", SQL.format(t=t)], capture_output=True, text=True)
        line = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
        if res.returncode or not line.startswith("{"):
            sys.exit(f"query on {t} failed: {res.stderr.strip() or res.stdout.strip()}")
        out[t] = {d: int(n) for d, n in json.loads(line)["rows"]}
    return out


def main(argv: list[str]) -> None:
    now = counts()
    print(json.dumps(now, indent=1))
    if argv:
        old = json.loads(open(argv[0]).read())
        for t in PIPELINES:
            a, b = old.get(t, {}), now[t]
            print(f"{t}: {sum(a.values())} -> {sum(b.values())}", file=sys.stderr)
            for d in sorted(set(a) | set(b)):
                if a.get(d, 0) != b.get(d, 0):
                    print(f"  {d}: {a.get(d, 0)} -> {b.get(d, 0)}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
