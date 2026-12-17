"""Today so far: the live counter behind the stats board's first line.

The nightly clavesa pipeline is the record, and it adds yesterday. This
Lambda is the second source the board reads for today: S3 starts it for
every CloudFront log file that lands (legacy standard logging, files
arrive a few minutes after the requests they hold), it parses the file,
keeps the /t.gif beacons of people, and adds the session ids to one
DynamoDB row per Helsinki day. Then it writes data/live.json to the site
bucket, which /stats/ reads.

Every number is a set of session ids, never a counter: visits are the
sessions seen, copies the sessions that copied the install command,
github the sessions that opened GitHub. ADD on a string set is a union,
so a file processed twice changes nothing. On top of that a marker row
per file makes the second run return early; the marker is written after
the day rows, so a run that failed halfway is retried in full, and the
sets make the retry harmless.

The same row holds the day by the hour, for the board's today chart:
v07, c07, g07 are the visits, copies and github sets of 07:00 to 07:59
Helsinki time. A visit is in the hour of its pageview beacon, a copy
or a GitHub click in the hour it happened, so a session that opens the
page at 07:58 and copies at 08:01 is one visit at 7 and one copy at 8.
The same sets, the same union, the same retry.

A backfill (scripts/live_backfill.py) rebuilds chosen days from the
log files on S3 with process(force=True, only_days=...); the marker
rows stay, so the S3 event keeps skipping files it has seen.

The bot filter is the pipeline's: clavesa's shared clavesa_bots, vendored
by `make live-build`. tests/test_live.py fails when the vendored copy is
not the pinned clavesa version's.

The Lambda judges each hit alone: it sees one log file and no earlier hits
of the session. It applies clavesa's per-hit rules (classify(): the user
agent, and Chrome older than 100 only from a datacenter IP) and leaves the
datacenter address alone out: bot_name() would make every datacenter hit a
bot, VPN and corporate-proxy readers too. The nightly run applies clavesa's
session rule (flag_bots with session= and event=, from v2.34.2): a
datacenter address is a bot only when its session saw at most one page view
and no interaction, and a bot user agent on one hit makes every hit of the
session a bot. Both need the whole session, so the live count can be higher
than the nightly one. A scanner from a datacenter that loads the tracker,
sends one pageview and does nothing else counts here as a visit and is gone
from the nightly numbers: on podbay.tienoo.com the nightly found 11 such
sessions from 2026-10-03 to 2026-12-16, about one a week. A session with a
bot user agent on some hits only (a Playwright run's unload beacons) counts
here too: the nightly found none to 2026-12-16. Decided at the v2.34.1
upgrade, measured at v2.34.2.

A session whose browser reported navigator.webdriver (wd=1 on
session_start, clavesa v2.34.3's tracker) is a headless browser here as in
the nightly: its id goes into the day row's wd set, and day_summary leaves
the sessions of both days' wd sets out of every count.

A day row holds every session id of the day, so a day of ten thousand
human visits would pass DynamoDB's item size. That day the nightly run
still has the full answer; this line only says "so far".

Environment: TABLE, SITE_BUCKET, LIVE_KEY (default data/live.json).
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import io
import sys
from urllib.parse import parse_qs, unquote, unquote_plus

SITE = "podbay"
TZ_NAME = "Europe/Helsinki"
LIVE_KEY = os.environ.get("LIVE_KEY", "data/live.json")
# Rows outlive their use by three months, like the raw logs.
TTL_DAYS = 100

# --- the bot filter: clavesa's shared classifier ------------------------------
# clavesa_bots.py and its ranges file are copied in by `make live-build`
# (infra/.build/live), from the runner of the pinned clavesa version
# (analytics/live/clavesa_bots.pin). Stdlib only; crawlerdetect adds the
# long tail when it is installed.
from clavesa_bots import classify  # noqa: E402


# --- the log file ------------------------------------------------------------
def parse_query(query: str) -> dict[str, str]:
    """cs-uri-query, double encoded, to {field: value}."""
    out: dict[str, str] = {}
    if not query or query == "-":
        return out
    for key, vals in parse_qs(query, keep_blank_values=True).items():
        if vals:
            out[key] = unquote(vals[0])
    return out


def local_time(q: dict[str, str], date: str, time: str) -> dt.datetime:
    """The beacon's own clock, the log's as the fallback, in Helsinki time."""
    from zoneinfo import ZoneInfo

    ts = None
    try:
        ms = int(q.get("t", ""))
        if 10**11 < ms < 10**13:
            ts = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)
    except ValueError:
        pass
    if ts is None:
        ts = dt.datetime.fromisoformat(f"{date}T{time}+00:00")
    return ts.astimezone(ZoneInfo(TZ_NAME))


def local_day(q: dict[str, str], date: str, time: str) -> str:
    return local_time(q, date, time).date().isoformat()


HOURS = [f"{h:02d}" for h in range(24)]
# The hour sets of a day row: the day set's first letter and the hour.
hour_key = {"visits": "v", "copies": "c", "github": "g"}


# Positional fallback for a file without a #Fields line.
_DEFAULT_FIELDS = ("date time x-edge-location sc-bytes c-ip cs-method cs(Host) cs-uri-stem "
                   "sc-status cs(Referer) cs(User-Agent) cs-uri-query").split()


def count(lines) -> dict[str, dict[str, set[str]]]:
    """{day: {"visits": sids, "copies": sids, "github": sids, "v07": sids,
    "c07": sids, ...}} of the people in one log file's lines: the day sets
    and, under the hour keys, the same by Helsinki hour. Crawls have no
    session and are not here."""
    fields = list(_DEFAULT_FIELDS)
    days: dict[str, dict[str, set[str]]] = {}
    for raw in lines:
        line = raw.rstrip("\n")
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("#Fields:"):
                fields = line[len("#Fields:"):].split()
            continue
        col = line.split("\t")
        if len(col) < len(fields):
            continue
        row = dict(zip(fields, col))
        if row.get("cs-uri-stem") != "/t.gif":
            continue
        q = parse_query(row.get("cs-uri-query", ""))
        sid = q.get("sid")
        if not q.get("e") or not sid:
            continue
        when = local_time(q, row["date"], row["time"])
        if q.get("wd", "").lower() in ("1", "true"):
            # navigator.webdriver (the tracker's wd=1 on session_start): the
            # whole session is a headless browser, as flag_bots(webdriver=)
            # makes it in the nightly. Kept as its own set, because the
            # session's other beacons can be in other files; day_summary
            # takes these sessions out of every count.
            days.setdefault(when.date().isoformat(), {"visits": set(), "copies": set(), "github": set()}) \
                .setdefault("wd", set()).add(sid)
            continue
        ua = row.get("cs(User-Agent)", "")
        # The per-hit name only; a datacenter IP alone is not a bot here
        # (see the module docstring).
        if classify(unquote(ua) if ua != "-" else "", row.get("c-ip"))[0]:
            continue
        day = days.setdefault(when.date().isoformat(), {"visits": set(), "copies": set(), "github": set()})
        hour = f"{when.hour:02d}"
        sel = q.get("sel", "")
        hit = {"visits": True,
               "copies": q["e"] == "copy" or (q["e"] == "click" and sel == "install-copy"),
               "github": q["e"] == "click" and "github" in sel}
        for name, yes in hit.items():
            if not yes:
                continue
            day[name].add(sid)
            if name != "visits" or q["e"] == "pageview":
                day.setdefault(hour_key[name] + hour, set()).add(sid)
    return days


# --- AWS ---------------------------------------------------------------------
def _table():
    import boto3

    return boto3.resource("dynamodb").Table(os.environ["TABLE"])


def _ttl() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp()) + TTL_DAYS * 86400


def process(bucket: str, key: str, force: bool = False, only_days=None) -> str:
    """One log file into the day rows. Returns what happened, for the log.
    force ignores the file's marker (a backfill); only_days keeps the
    rows of the other days as they are."""
    import boto3

    table = _table()
    marker = {"pk": f"file#{key}"}
    if not force and "pk" in table.get_item(Key=marker, ProjectionExpression="pk").get("Item", {}):
        return "skipped, seen before"
    body = boto3.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read()
    with gzip.open(io.BytesIO(body), "rt", encoding="utf-8", errors="replace") as f:
        days = count(f)
    if only_days is not None:
        days = {day: sets for day, sets in days.items() if day in only_days}
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for day, sets in sorted(days.items()):
        adds = {name: sids for name, sids in sets.items() if sids}
        if not adds:
            continue
        names = {f"#{n}": n for n in adds}
        values = {f":{n}": sids for n, sids in adds.items()}
        table.update_item(
            Key={"pk": f"{SITE}#{day}"},
            UpdateExpression="ADD " + ", ".join(f"#{n} :{n}" for n in adds) + ", files :one SET updated = :now, #ttl = :ttl",
            ExpressionAttributeNames={**names, "#ttl": "ttl"},
            ExpressionAttributeValues={**values, ":one": 1, ":now": now, ":ttl": _ttl()},
        )
    table.put_item(Item={**marker, "done": now, "ttl": _ttl()})
    return "counted " + ", ".join(f"{d}: {len(s['visits'])} visits" for d, s in sorted(days.items())) if days else "no people in it"


def day_summary(item: dict, webdriver=frozenset()) -> dict:
    """A day row as the board reads it: the counts, and hours as 24
    [visits, copies, github] triples, midnight first. The sessions in
    webdriver (the wd sets of the days published) and in the row's own wd
    set are no visit, copy or GitHub click."""
    drop = set(webdriver) | set(item.get("wd", ()))

    def n(key: str) -> int:
        return len(set(item.get(key, ())) - drop)

    return {
        "visits": n("visits"),
        "copies": n("copies"),
        "github": n("github"),
        "files": int(item.get("files", 0)),
        "hours": [[n(k + h) for k in ("v", "c", "g")] for h in HOURS],
    }


def publish() -> dict:
    """data/live.json: today and yesterday, Helsinki time."""
    import boto3
    from zoneinfo import ZoneInfo

    table = _table()
    today = dt.datetime.now(ZoneInfo(TZ_NAME)).date()
    out = {"site": SITE, "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "days": {}}
    items = {day.isoformat(): table.get_item(Key={"pk": f"{SITE}#{day.isoformat()}"}).get("Item", {})
             for day in (today - dt.timedelta(days=1), today)}
    # A session that runs past midnight has its wd=1 in one day's row only.
    webdriver = set().union(*(item.get("wd", ()) for item in items.values()))
    for day, item in items.items():
        out["days"][day] = day_summary(item, webdriver)
    boto3.client("s3").put_object(
        Bucket=os.environ["SITE_BUCKET"], Key=LIVE_KEY, Body=json.dumps(out).encode(),
        ContentType="application/json", CacheControl="public, max-age=60",
    )
    return out


def handler(event, context):
    for rec in event.get("Records", []):
        bucket = rec["s3"]["bucket"]["name"]
        key = unquote_plus(rec["s3"]["object"]["key"])
        print(f"{key}: {process(bucket, key)}")
    out = publish()
    print("published " + json.dumps(out["days"]))
    return out
