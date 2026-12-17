"""events — CloudFront hits of app.podbay.tienoo.com, the phone app, one
typed table: the /t.gif beacons, plus the page requests of crawlers that
never run the tracker. A copy of podbay-traffic's transform; the `site`
column is the constant 'podbay-mobile'.

The beacon query string is DOUBLE URL-encoded. The tracker encodes each
value, then CloudFront encodes the whole field again when it writes the
log, so parse_qs peels one layer and unquote peels the other.

Positional columns of a CloudFront standard log (headerless TSV):
  _c0 date  _c1 time  _c2 x-edge-location  _c4 c-ip  _c7 cs-uri-stem
  _c10 cs(User-Agent)  _c11 cs-uri-query

The client IP (_c4) is read here and dropped: it feeds the country lookup
(a bisect over DB-IP's free country ranges, the reference data the
clavesa.dev site builds monthly and keeps in its log bucket) and nothing
of it survives into the table. The raw logs keep it for their 90 days and
that is where it stays.

The user agent gives three things and is then dropped too: whether the
request is a crawler, and which one, so the board can say "Googlebot came
twice"; the OS; and the device class. podbay only runs on macOS, so the
OS is the one qualifying fact about a visitor this site can know.

Crawlers mostly fetch the page and never execute tracker.js, so a beacon
table alone would say "no crawlers". Their requests for the page,
robots.txt and the sitemap come in as the event `crawl`, with no session.

Days and hours are Helsinki time. The person reading the board lives
there, and "who comes at nine in the morning" is a question about their
clock.

Every beacon field rides along in the `q` map rather than being
flattened, so a new event needs no schema change here to be countable.

Bots are flagged, never dropped: human metrics filter on is_bot and the
crawler story stays visible. The classifier is clavesa's shared flag_bots
(runner image, ADR-043).

podbay's own checks (make mobile-test) add the token podbay-check to the user
agent, and flag_bots files them as bots through extra_tokens.
"""

import bisect
import ipaddress
import os
from urllib.parse import parse_qs, unquote

from clavesa_bots import flag_bots
from pyspark.sql import DataFrame, functions as F
from pyspark.sql.types import MapType, StringType


def _parse_qs(query):
    """cs-uri-query -> {beacon field: fully decoded value}."""
    out = {}
    if not query or query == "-":
        return out
    for key, vals in parse_qs(query, keep_blank_values=True).items():
        if vals:
            out[key] = unquote(vals[0])
    return out


def _ua(raw):
    """cs(User-Agent) is URL-encoded once by CloudFront; '-' is none."""
    if not raw or raw == "-":
        return ""
    return unquote(raw)


_CHECK_TOKEN = "podbay-check"
_EARLY_CHECK_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1"
)


def _os(ua):
    """Coarse OS. iPad before Mac: an iPad on the desktop site says Macintosh."""
    if not ua:
        return "unknown"
    if "iPhone" in ua or "iPod" in ua:
        return "iOS"
    if "iPad" in ua:
        return "iPadOS"
    if "Android" in ua:
        return "Android"
    if "Windows" in ua:
        return "Windows"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "macOS"
    if "CrOS" in ua:
        return "ChromeOS"
    if "Linux" in ua or "X11" in ua:
        return "Linux"
    return "other"


def _device(ua):
    if not ua:
        return "unknown"
    if "iPad" in ua or ("Android" in ua and "Mobile" not in ua) or "Tablet" in ua:
        return "tablet"
    if "Mobile" in ua or "iPhone" in ua or "Android" in ua:
        return "phone"
    return "desktop"


# --- Country: a bisect over DB-IP's free country ranges ---------------------
# Flat "start end CC" files, one per IP family, from
# clavesa-dev/site/analytics/reference-data/. Downloaded once per Python
# worker; anything missing leaves the lookup answering "ZZ" rather than
# failing the night's run.
_REF_BUCKET = os.environ.get("GEO_REF_BUCKET", "clavesa-cloudfront-logs")
_REF_PREFIX = os.environ.get("GEO_REF_PREFIX", "reference-data")
_cc_loaded = False
_cc = {4: ([], [], []), 6: ([], [], [])}


def _download_once(s3, key, dest):
    if not os.path.exists(dest):
        tmp = f"{dest}.{os.getpid()}.tmp"
        s3.download_file(_REF_BUCKET, key, tmp)
        os.replace(tmp, dest)
    return dest


def _load_ranges(path):
    starts, ends, codes = [], [], []
    with open(path) as f:
        for line in f:
            parts = line.split()
            if len(parts) == 3 and not parts[0].startswith("#"):
                starts.append(int(parts[0]))
                ends.append(int(parts[1]))
                codes.append(parts[2])
    return starts, ends, codes


def _ensure_ranges():
    global _cc_loaded, _cc
    if _cc_loaded:
        return
    try:
        import boto3

        s3 = boto3.client("s3")
        v4 = _download_once(s3, f"{_REF_PREFIX}/country_ranges_v4.txt", "/tmp/cc_v4.txt")
        v6 = _download_once(s3, f"{_REF_PREFIX}/country_ranges_v6.txt", "/tmp/cc_v6.txt")
        _cc = {4: _load_ranges(v4), 6: _load_ranges(v6)}
    except Exception:
        _cc = {4: ([], [], []), 6: ([], [], [])}
    _cc_loaded = True


def _country(ip):
    """ISO alpha-2 code, 'ZZ' when unknown. Never raises."""
    if not ip or ip == "-":
        return "ZZ"
    try:
        _ensure_ranges()
        addr = ipaddress.ip_address(ip)
        starts, ends, codes = _cc[addr.version]
        if not starts:
            return "ZZ"
        x = int(addr)
        i = bisect.bisect_right(starts, x) - 1
        if i >= 0 and x <= ends[i]:
            return codes[i] or "ZZ"
        return "ZZ"
    except Exception:
        return "ZZ"


# The page requests that say "a crawler was here". Images, CSS and the
# tracker itself are left out: one visit fetches them all, and the count
# would be a count of assets, not of visits.
_CRAWL_PATHS = ("/", "/index.html", "/robots.txt", "/sitemap.xml")

# The app's own events that only a person causes, beside clavesa's click,
# scroll, inp and email_click: tab, send and reply-open fire only on a tap
# (go() runs from tap handlers only; fromHash does not send tab). Never an
# event that fires on load, on a timer or by itself: viewport-stuck (a
# timer), push-open, error, passkey, signin, push, view or displayed.
# push-open fires on a tap on a push card (app.js:1234) but also on load
# after a notification opened the app (app.js:1412), so it stays out.
INTERACTION_EVENTS = ("tab", "send", "reply-open")


def transform(spark, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    parse_udf = F.udf(_parse_qs, MapType(StringType(), StringType()))
    ua_udf = F.udf(_ua, StringType())
    os_udf = F.udf(_os, StringType())
    device_udf = F.udf(_device, StringType())
    country_udf = F.udf(_country, StringType())

    has_query = F.col("_c11").isNotNull() & (F.col("_c11") != "") & (F.col("_c11") != "-")
    beacon = (F.col("_c7") == "/t.gif") & has_query
    page = F.col("_c7").isin(*_CRAWL_PATHS)
    crawl = (F.col("bot_name") != "") & page

    # The session id and the event name come before flag_bots, which needs
    # both for its session rule (clavesa v2.34.2, ADR-043): one bot verdict
    # per session, and a datacenter address is a bot only when its session
    # saw at most one page view and no interaction. A row that is not a
    # beacon has no session, and a datacenter address alone makes it a bot.
    # Only beacons and page requests go in: the rows left out have no
    # session, so no verdict changes, and the session window shuffles less.
    # A page request is kept as a crawl only when flag_bots names a bot.
    # viewport and webdriver come from session_start (clavesa v2.34.3): a
    # datacenter session with a headless driver's window is a bot, and a
    # browser that reports navigator.webdriver (wd=1) makes its whole
    # session a headless browser, from any IP.
    logs = (
        inputs["logs"]
        .where(beacon | page)
        .withColumn("ua", ua_udf(F.col("_c10")))
        .withColumn("q", F.when(beacon, parse_udf(F.col("_c11"))))
        .withColumn("sid", F.when(F.col("q")["sid"] != "", F.col("q")["sid"]))
        .withColumn("e", F.when(F.col("_c7") == "/t.gif", F.col("q")["e"]).otherwise(F.lit("crawl")))
        .withColumn("viewport", F.expr(
            "CASE WHEN q['e'] = 'session_start' AND nullif(q['vw'], '') IS NOT NULL "
            "AND nullif(q['vh'], '') IS NOT NULL THEN concat(q['vw'], 'x', q['vh']) END"))
        .withColumn("webdriver", F.expr("nullif(q['wd'], '')"))
    )
    hits = (
        flag_bots(
            logs,
            ua="ua",
            ip="_c4",
            session="sid",
            event="e",
            extra_tokens=("podbay-check",),
            interaction_events=INTERACTION_EVENTS,
            viewport="viewport",
            webdriver="webdriver",
        )
        .where(beacon | crawl)
        .withColumn("site", F.lit("podbay-mobile"))
    )

    # The beacon's own millisecond clock; the log's time is the fallback so
    # a wrong device clock cannot misfile events forever.
    ts_utc = F.coalesce(
        F.expr("timestamp_millis(TRY_CAST(q['t'] AS BIGINT))"),
        F.to_timestamp(F.concat_ws(" ", F.col("_c0"), F.col("_c1"))),
    )
    ts_local = F.from_utc_timestamp(ts_utc, "Europe/Helsinki")

    # Before 2026-11-09 podbay's own check runs (make mobile-test) sent
    # Playwright's iPhone 16 string bare, with no podbay-check token. That
    # string is also what the real phone sends, so no user-agent rule can
    # tell them apart; the reviewed logs show 23 such runs on 2026-11-08
    # (one address, a new device id each), and the real phone is not in the
    # logs before then. From 2026-11-09 the token is in every check run's
    # user agent and this rule stops. A later untagged Playwright run
    # (2026-11-17) cannot be told from the phone and counts as a visit.
    _early_check = (
        (F.to_date(ts_local) < F.lit("2026-11-09").cast("date"))
        & (F.col("ua") == _EARLY_CHECK_UA)
    )
    # Own check runs keep the name podbay-check in the bot breakdown, not
    # flag_bots' "headless browser".
    _own_check = _early_check | F.lower(F.col("ua")).contains(_CHECK_TOKEN)

    events = hits.select(
        F.col("site"),
        F.col("e"),
        F.col("q")["uid"].alias("uid"),
        F.col("sid"),
        F.when(F.col("_c7") == "/t.gif", F.col("q")["p"]).otherwise(F.col("_c7")).alias("path"),
        ts_utc.alias("event_ts"),
        F.to_date(ts_local).alias("day"),
        F.hour(ts_local).alias("hour"),
        # 1 = Monday .. 7 = Sunday, so a weekday-by-hour grid sorts itself.
        (((F.dayofweek(ts_local) + 5) % 7) + 1).alias("weekday"),
        F.col("_c2").alias("edge"),
        (F.col("is_bot") | _own_check).alias("is_bot"),
        F.when(_own_check, F.lit(_CHECK_TOKEN)).otherwise(F.col("bot_name")).alias("bot_name"),
        os_udf(F.col("ua")).alias("os"),
        device_udf(F.col("ua")).alias("device"),
        country_udf(F.col("_c4")).alias("country"),
        F.col("q").alias("q"),
    ).where(F.col("e").isNotNull() & (F.col("e") != ""))

    return {"default": events}
